import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { json, mockApi } from "@/test/mockApi";
import { renderApp } from "@/test/render";

import { aModule, aTopicMap, someQuestions } from "../fixtures";
import type { Material, PastPaper } from "./api";
import { openPdf, type PdfDocument } from "./pdf";
import { TRANSCRIBE_CONSENT, type Transcription } from "./transcribing";

// pdf.js at the module boundary: jsdom has no canvas.
vi.mock("./pdf", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./pdf")>();
  return { ...actual, openPdf: vi.fn() };
});
const open = vi.mocked(openPdf);

/** A document whose pages "draw" at once; records which pages were drawn. */
function aPdf(numPages = 3) {
  const drawn: number[] = [];
  const doc: PdfDocument = {
    numPages,
    destroy: vi.fn(),
    render: (page) => {
      drawn.push(page);
      return { promise: Promise.resolve(), cancel: vi.fn() };
    },
  };
  open.mockResolvedValue(doc);
  return drawn;
}

function aMaterial(overrides: Partial<Material> = {}): Material {
  return {
    id: "mat1",
    module_id: "m1",
    kind: "past_paper",
    title: "ST1 paper",
    original_filename: "ST1 paper.pdf",
    content_type: "application/pdf",
    size_bytes: 1024 * 1024,
    sha256: "a".repeat(64),
    page_count: 3,
    scanned_page_count: 2,
    status: "ready",
    error: null,
    retrying: false,
    allow_ai: true,
    paper: { year: 2017, sitting: "test_1", own_submission: false, excluded_page_count: 0 },
    created_at: "2026-12-07T10:00:00Z",
    updated_at: "2026-12-07T10:00:00Z",
    ...overrides,
  };
}

const PAPER: PastPaper = {
  year: 2017,
  sitting: "test_1",
  printed_total: null,
  excluded_pages: [],
  own_submission: false,
  parse_status: "not_parsed",
  question_count: 0,
};

const PAGES = [
  { page_number: 1, title: null, char_count: 900, is_scanned: false },
  { page_number: 2, title: null, char_count: 0, is_scanned: true },
  { page_number: 3, title: null, char_count: 0, is_scanned: true },
];

function state(overrides: Partial<Transcription> = {}): Transcription {
  return {
    pages_needed: [2, 3],
    pages_done: [],
    blocked: null,
    status: "idle",
    error: null,
    ...overrides,
  };
}

function serve(material: Material, routes: Parameters<typeof mockApi>[0] = {}) {
  return mockApi({
    "GET /modules/:id": () => aModule(),
    "GET /sessions/active": () => null,
    "GET /modules/:id/materials": () => [material],
    "GET /modules/:id/topic-map": () => aTopicMap(),
    "GET /modules/:id/topic-map/materials": () => [],
    "GET /materials/:id/paper": () => PAPER,
    "GET /materials/:id/pages": () => PAGES,
    "GET /materials/:id/questions": () => someQuestions(),
    ...routes,
  });
}

async function openDetails() {
  renderApp("/modules/m1?tab=materials");
  const user = userEvent.setup();
  const row = await screen.findByRole("listitem", { name: "ST1 paper" });
  await user.click(within(row).getByRole("button", { name: "Actions for ST1 paper" }));
  await user.click(await screen.findByRole("menuitem", { name: "Paper details" }));
  const dialog = await screen.findByRole("dialog", { name: "Paper details" });
  return { user, row, dialog };
}

test.each([
  [
    "details_missing",
    "Add the year and sitting first, and leave out any page with someone's answers, marks or name.",
  ],
  ["ai_off", "Turn on Allow AI for this paper to transcribe its scanned pages."],
  ["own_script", "This is your own script. It's never sent to AI."],
] as const)("a blocked paper says why (%s) and offers no button", async (reason, words) => {
  serve(aMaterial(), {
    "GET /materials/:id/transcription": () => state({ pages_needed: [], blocked: reason }),
  });
  const { dialog } = await openDetails();

  expect(await within(dialog).findByText(words)).toBeInTheDocument();
  expect(within(dialog).getByText("Some pages have no readable text.")).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: /Transcribe/ })).not.toBeInTheDocument();
});

test("a paper with no scanned pages has no Scanned pages section", async () => {
  serve(aMaterial({ scanned_page_count: 0 }), {
    "GET /materials/:id/transcription": () => state({ pages_needed: [], blocked: "nothing_to_do" }),
  });
  const { dialog } = await openDetails();
  await within(dialog).findByText("Pages to leave out");
  await waitFor(() => expect(within(dialog).queryByText("Scanned pages")).not.toBeInTheDocument());
});

test("transcribing asks first, with the count, a thumbnail of each page and where they go", async () => {
  const drawn = aPdf();
  let current = state();
  const { calls } = serve(aMaterial(), {
    "GET /materials/:id/transcription": () => current,
    "POST /materials/:id/transcription": () => (current = state({ status: "queued" })),
  });
  const { user, dialog } = await openDetails();

  expect(
    await within(dialog).findByText(
      "2 pages have no readable text. Transcribe them with AI to use this paper.",
    ),
  ).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Transcribe 2 pages…" }));

  const confirm = await screen.findByRole("dialog", { name: "Transcribe 2 pages?" });
  expect(within(confirm).getByText(TRANSCRIBE_CONSENT)).toBeInTheDocument();
  const thumbs = within(confirm).getByRole("list", { name: "Pages to send" });
  expect(await within(thumbs).findByRole("img", { name: "Page 2" })).toBeInTheDocument();
  expect(within(thumbs).getByRole("img", { name: "Page 3" })).toBeInTheDocument();
  await waitFor(() => expect(drawn.sort()).toEqual([2, 3]));
  expect(calls.some((c) => c.method === "POST")).toBe(false);

  await user.click(within(confirm).getByRole("button", { name: "Transcribe 2 pages" }));

  await waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "Transcribe 2 pages?" })).not.toBeInTheDocument(),
  );
  expect(
    calls.filter((c) => c.method === "POST" && c.path.endsWith("/transcription")),
  ).toHaveLength(1);
  expect(await within(dialog).findByText("Transcribing: 0 of 2 pages")).toBeInTheDocument();
});

test("Cancel sends nothing", async () => {
  aPdf();
  const { calls } = serve(aMaterial(), {
    "GET /materials/:id/transcription": () => state(),
  });
  const { user, dialog } = await openDetails();
  await user.click(await within(dialog).findByRole("button", { name: "Transcribe 2 pages…" }));
  const confirm = await screen.findByRole("dialog", { name: "Transcribe 2 pages?" });
  await user.click(within(confirm).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: /Transcribe/ })).toBeNull());
  expect(calls.some((c) => c.method === "POST")).toBe(false);
});

test("a running transcription shows its progress in the dialog and on the row", async () => {
  serve(aMaterial(), {
    "GET /materials/:id/transcription": () =>
      state({ status: "running", pages_done: [2], pages_needed: [3] }),
  });
  const { row, dialog } = await openDetails();
  expect(await within(row).findByText("Transcribing: 1 of 2 pages")).toBeInTheDocument();
  expect(await within(dialog).findByText("Transcribing: 1 of 2 pages")).toBeInTheDocument();
});

test("a finished transcription says how many pages were read", async () => {
  serve(aMaterial(), {
    "GET /materials/:id/transcription": () =>
      state({ pages_needed: [], pages_done: [2, 3], blocked: "nothing_to_do" }),
  });
  const { dialog } = await openDetails();
  expect(await within(dialog).findByText("2 pages transcribed by AI.")).toBeInTheDocument();
});

test("a failed transcription shows why, and Try again continues it", async () => {
  let current = state({
    status: "failed",
    pages_done: [2],
    pages_needed: [3],
    error: "The AI providers were too busy to read these pages.",
  });
  const { calls } = serve(aMaterial(), {
    "GET /materials/:id/transcription": () => current,
    "POST /materials/:id/transcription": () =>
      (current = state({ status: "queued", pages_done: [2], pages_needed: [3] })),
  });
  const { user, row, dialog } = await openDetails();

  expect(await within(dialog).findByRole("alert")).toHaveTextContent(
    "The AI providers were too busy to read these pages.",
  );
  expect(within(row).getByText("Transcription stopped: see Paper details")).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Try again" }));

  expect(await within(dialog).findByText("Transcribing: 1 of 2 pages")).toBeInTheDocument();
  expect(calls.filter((c) => c.method === "POST")).toHaveLength(1);
});

test("a start the server refuses shows its reason", async () => {
  aPdf();
  serve(aMaterial(), {
    "GET /materials/:id/transcription": () => state(),
    "POST /materials/:id/transcription": () =>
      json({ detail: "This paper is already being transcribed." }, 409),
  });
  const { user, dialog } = await openDetails();
  await user.click(await within(dialog).findByRole("button", { name: "Transcribe 2 pages…" }));
  const confirm = await screen.findByRole("dialog", { name: "Transcribe 2 pages?" });
  await user.click(within(confirm).getByRole("button", { name: "Transcribe 2 pages" }));
  expect(await within(confirm).findByRole("alert")).toHaveTextContent(
    "This paper is already being transcribed.",
  );
});

test("the viewer shows a page's transcription under its image", async () => {
  aPdf();
  serve(aMaterial(), {
    "GET /materials/:id/transcription": () =>
      state({ pages_needed: [], pages_done: [2], blocked: "nothing_to_do" }),
    "GET /materials/:id/pages/:n": ({ params }) => ({
      ...PAGES[Number(params.n) - 1],
      text: "",
      transcription: params.n === "2" ? "Question 2\na) Define a salt. (5)" : null,
    }),
  });
  renderApp("/modules/m1?tab=materials");
  const user = userEvent.setup();
  const row = await screen.findByRole("listitem", { name: "ST1 paper" });
  await user.click(within(row).getByRole("button", { name: "View ST1 paper" }));
  const viewer = await screen.findByRole("dialog", { name: "ST1 paper" });
  await user.click(within(viewer).getByRole("button", { name: /Page 2/ }));

  const read = await within(viewer).findByRole("region", { name: "Transcribed by AI" });
  expect(read).toHaveTextContent("a) Define a salt. (5)");
});

test("an own script can't change kind: the dialog shows why", async () => {
  serve(aMaterial({ allow_ai: false }), {
    "GET /materials/:id/transcription": () => state({ pages_needed: [], blocked: "own_script" }),
    "PATCH /materials/:id": () =>
      json(
        { detail: "This is marked as your own script. Untick that in Paper details first." },
        409,
      ),
  });
  renderApp("/modules/m1?tab=materials");
  const user = userEvent.setup();
  const row = await screen.findByRole("listitem", { name: "ST1 paper" });
  await user.click(within(row).getByRole("button", { name: "Actions for ST1 paper" }));
  await user.click(await screen.findByRole("menuitem", { name: "Change kind" }));
  const dialog = await screen.findByRole("dialog", { name: "Change kind" });
  await user.selectOptions(within(dialog).getByLabelText("Kind"), "notes");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));

  expect(await within(dialog).findByRole("alert")).toHaveTextContent(
    "This is marked as your own script. Untick that in Paper details first.",
  );
});
