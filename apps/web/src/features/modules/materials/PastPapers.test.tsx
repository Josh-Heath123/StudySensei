import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { json, mockApi } from "@/test/mockApi";
import { renderApp } from "@/test/render";

import { aModule, aTopicMap, someQuestions } from "../fixtures";
import type { Material, PastPaper } from "./api";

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
    scanned_page_count: 0,
    status: "ready",
    error: null,
    retrying: false,
    allow_ai: true,
    paper: { year: null, sitting: null, own_submission: false, excluded_page_count: 0 },
    created_at: "2026-12-07T10:00:00Z",
    updated_at: "2026-12-07T10:00:00Z",
    ...overrides,
  };
}

function aPaper(overrides: Partial<PastPaper> = {}): PastPaper {
  return {
    year: null,
    sitting: null,
    printed_total: null,
    excluded_pages: [],
    own_submission: false,
    parse_status: "not_parsed",
    question_count: 0,
    ...overrides,
  };
}

const PAGES = [1, 2, 3].map((n) => ({
  page_number: n,
  title: null,
  char_count: 20,
  is_scanned: false,
}));

const file = (name: string) =>
  new File([new Uint8Array(1024)], name, { type: "application/octet-stream" });

function serve(list: Material[], routes: Parameters<typeof mockApi>[0] = {}) {
  return mockApi({
    "GET /modules/:id": () => aModule(),
    "GET /sessions/active": () => null,
    "GET /modules/:id/materials": () => list,
    "GET /modules/:id/topic-map": () => aTopicMap(),
    "GET /modules/:id/topic-map/materials": () => [],
    "GET /materials/:id/questions": () => someQuestions(),
    "GET /materials/:id/transcription": () => ({
      pages_needed: [],
      pages_done: [],
      blocked: "nothing_to_do",
      status: "idle",
      error: null,
    }),
    ...routes,
  });
}

const openTab = () => renderApp("/modules/m1?tab=materials");

test("a staged past paper takes a year, sitting and own-script flag, and sends them", async () => {
  const list: Material[] = [];
  const { calls } = serve(list, {
    "POST /modules/:id/materials": () => {
      list.push(aMaterial());
      return json(list[0], 201);
    },
  });
  openTab();
  const user = userEvent.setup();
  await screen.findByText(/No materials yet/);

  await user.upload(screen.getByLabelText("Files to upload"), file("ST1 notes.pdf"));
  const row = screen.getByRole("listitem", { name: "ST1 notes.pdf" });
  // Not a past paper: no paper fields.
  expect(within(row).queryByLabelText("Year")).not.toBeInTheDocument();
  expect(within(row).queryByRole("checkbox", { name: /own answered script/ })).toBeNull();

  await user.selectOptions(within(row).getByLabelText("Kind"), "past_paper");
  await user.type(within(row).getByLabelText("Year"), "2017");
  const sitting = within(row).getByLabelText("Sitting");
  expect(
    within(sitting)
      .getAllByRole("option")
      .map((o) => o.textContent),
  ).toEqual([
    "Not set",
    "Semester test 1",
    "Semester test 2",
    "Semester test 3",
    "Exam",
    "Supplementary",
    "Other",
  ]);
  await user.selectOptions(sitting, "test_1");

  const allowAi = within(row).getByRole("checkbox", { name: "Allow AI processing" });
  expect(allowAi).toBeChecked();
  await user.click(within(row).getByRole("checkbox", { name: "This is my own answered script" }));
  expect(allowAi).not.toBeChecked();
  expect(allowAi).toBeDisabled();
  expect(allowAi).toHaveAccessibleDescription("Your own scripts are never sent to AI or parsed.");

  await user.click(screen.getByRole("button", { name: "Upload 1 file" }));
  await screen.findByRole("listitem", { name: "ST1 paper" });
  expect(calls.find((c) => c.method === "POST")?.body).toEqual({
    file: { name: expect.any(String), size: 1024 },
    kind: "past_paper",
    title: "ST1 notes",
    allow_ai: "false",
    year: "2017",
    sitting: "test_1",
    own_submission: "true",
  });
});

test("unticking own script lets Allow AI be ticked again", async () => {
  serve([]);
  openTab();
  const user = userEvent.setup();
  await screen.findByText(/No materials yet/);

  await user.upload(screen.getByLabelText("Files to upload"), file("Exam 2020.pdf"));
  const row = screen.getByRole("listitem", { name: "Exam 2020.pdf" });
  const own = within(row).getByRole("checkbox", { name: "This is my own answered script" });
  const allowAi = within(row).getByRole("checkbox", { name: "Allow AI processing" });
  await user.click(own);
  await user.click(own);
  expect(allowAi).toBeEnabled();
  expect(allowAi).not.toBeChecked();
  await user.click(allowAi);
  expect(allowAi).toBeChecked();
});

test("a bad year keeps the file staged with the reason", async () => {
  const { calls } = serve([]);
  openTab();
  const user = userEvent.setup();
  await screen.findByText(/No materials yet/);

  await user.upload(screen.getByLabelText("Files to upload"), file("Exam.pdf"));
  const row = screen.getByRole("listitem", { name: "Exam.pdf" });
  await user.type(within(row).getByLabelText("Year"), "1950");
  await user.click(screen.getByRole("button", { name: "Upload 1 file" }));

  expect(await within(row).findByRole("alert")).toHaveTextContent(
    "Not uploaded: Enter a year from 1990 to 2100.",
  );
  expect(calls.some((c) => c.method === "POST")).toBe(false);
});

test("the list shows a past paper's sitting and year, or a link to add them", async () => {
  serve([
    aMaterial({
      id: "a",
      title: "Dated",
      paper: { year: 2017, sitting: "test_1", own_submission: true, excluded_page_count: 2 },
      allow_ai: false,
    }),
    aMaterial({ id: "b", title: "Undated" }),
    aMaterial({ id: "c", title: "Slides", kind: "slides", paper: null }),
  ]);
  openTab();

  const dated = await screen.findByRole("listitem", { name: "Dated" });
  expect(within(dated).getByText("Test 1 · 2017")).toBeInTheDocument();
  expect(within(dated).getByText("Own script: never sent to AI")).toBeInTheDocument();
  expect(within(dated).getByText("2 pages left out")).toBeInTheDocument();
  expect(within(dated).getByRole("checkbox", { name: "Allow AI" })).toBeDisabled();
  const undated = screen.getByRole("listitem", { name: "Undated" });
  expect(within(undated).getByRole("button", { name: "Add year and sitting" })).toBeVisible();
  const slides = screen.getByRole("listitem", { name: "Slides" });
  expect(within(slides).queryByText(/year and sitting/)).not.toBeInTheDocument();
});

test("Paper details saves the year, sitting, total and pages to leave out", async () => {
  let paper = aPaper();
  const { calls } = serve([aMaterial()], {
    "GET /materials/:id/paper": () => paper,
    "PATCH /materials/:id/paper": ({ body }) => (paper = { ...paper, ...(body as object) }),
    "GET /materials/:id/pages": () => PAGES,
  });
  openTab();
  const user = userEvent.setup();

  const row = await screen.findByRole("listitem", { name: "ST1 paper" });
  await user.click(within(row).getByRole("button", { name: "Add year and sitting" }));
  const dialog = await screen.findByRole("dialog", { name: "Paper details" });
  expect(
    within(dialog).getByText(
      "Leave out any page with someone's answers, marks or name. Left-out pages are never sent to AI or parsed.",
    ),
  ).toBeInTheDocument();
  expect(within(dialog).getByText("No pages left out")).toBeInTheDocument();

  await user.type(within(dialog).getByLabelText("Year"), "2018");
  await user.selectOptions(within(dialog).getByLabelText("Sitting"), "exam");
  await user.type(within(dialog).getByLabelText("Printed total"), "37.5");
  await user.click(within(dialog).getByRole("checkbox", { name: "Leave out page 3" }));
  await user.click(within(dialog).getByRole("checkbox", { name: "Leave out page 2" }));
  expect(within(dialog).getByText("2 pages left out")).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Save" }));

  await waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "Paper details" })).not.toBeInTheDocument(),
  );
  expect(calls.find((c) => c.method === "PATCH")).toEqual({
    method: "PATCH",
    path: "/materials/mat1/paper",
    body: {
      year: 2018,
      sitting: "exam",
      printed_total: 37.5,
      own_submission: false,
      excluded_pages: [2, 3],
    },
  });
});

test("Paper details opens from the row's menu, and View opens the viewer at that page", async () => {
  serve([aMaterial({ content_type: "text/plain", page_count: null })], {
    "GET /materials/:id/paper": () => aPaper({ year: 2017, excluded_pages: [1] }),
    "GET /materials/:id/pages": () => PAGES,
    "GET /materials/:id/pages/:n": ({ params }) => ({
      ...PAGES[Number(params.n) - 1],
      text: `Text of page ${params.n}`,
    }),
  });
  openTab();
  const user = userEvent.setup();

  const row = await screen.findByRole("listitem", { name: "ST1 paper" });
  await user.click(within(row).getByRole("button", { name: "Actions for ST1 paper" }));
  await user.click(await screen.findByRole("menuitem", { name: "Paper details" }));
  const dialog = await screen.findByRole("dialog", { name: "Paper details" });
  expect(within(dialog).getByLabelText("Year")).toHaveValue("2017");
  expect(await within(dialog).findByRole("checkbox", { name: "Leave out page 1" })).toBeChecked();
  expect(within(dialog).getByText("1 page left out")).toBeInTheDocument();

  await user.click(within(dialog).getByRole("button", { name: "View page 2" }));
  const viewer = await screen.findByRole("dialog", { name: "ST1 paper" });
  expect(await within(viewer).findByText("Text of page 2")).toBeInTheDocument();
});

test("marking it your own script says AI turns off, and an error keeps the dialog open", async () => {
  serve([aMaterial()], {
    "GET /materials/:id/paper": () => aPaper(),
    "GET /materials/:id/pages": () => PAGES,
    "PATCH /materials/:id/paper": () => json({ detail: "Something went wrong." }, 500),
  });
  openTab();
  const user = userEvent.setup();

  const row = await screen.findByRole("listitem", { name: "ST1 paper" });
  await user.click(within(row).getByRole("button", { name: "Add year and sitting" }));
  const dialog = await screen.findByRole("dialog", { name: "Paper details" });
  await user.click(
    await within(dialog).findByRole("checkbox", { name: "This is my own answered script" }),
  );
  expect(within(dialog).getByText(/Saving turns AI off for it\./)).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("Something went wrong.");
});

test("changing a past paper with questions to another kind asks first", async () => {
  const list = [aMaterial()];
  const { calls } = serve(list, {
    "GET /materials/:id/paper": () => aPaper({ question_count: 4 }),
    "PATCH /materials/:id": ({ body }) => ({ ...list[0], ...(body as object), paper: null }),
  });
  openTab();
  const user = userEvent.setup();

  const row = await screen.findByRole("listitem", { name: "ST1 paper" });
  await user.click(within(row).getByRole("button", { name: "Actions for ST1 paper" }));
  await user.click(await screen.findByRole("menuitem", { name: "Change kind" }));
  const dialog = await screen.findByRole("dialog", { name: "Change kind" });
  await user.selectOptions(within(dialog).getByLabelText("Kind"), "notes");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));

  const confirm = await screen.findByRole("dialog", { name: "Change ST1 paper to Notes?" });
  expect(within(confirm).getByText("This removes 4 past questions.")).toBeInTheDocument();
  expect(calls.some((c) => c.method === "PATCH")).toBe(false);
  await user.click(within(confirm).getByRole("button", { name: "Change kind" }));

  await waitFor(() =>
    expect(calls.find((c) => c.method === "PATCH")).toEqual({
      method: "PATCH",
      path: "/materials/mat1",
      body: { kind: "notes" },
    }),
  );
});

test("a past paper without questions changes kind without a confirmation", async () => {
  const list = [aMaterial()];
  const { calls } = serve(list, {
    "GET /materials/:id/paper": () => aPaper(),
    "PATCH /materials/:id": ({ body }) => ({ ...list[0], ...(body as object), paper: null }),
  });
  openTab();
  const user = userEvent.setup();

  const row = await screen.findByRole("listitem", { name: "ST1 paper" });
  await user.click(within(row).getByRole("button", { name: "Actions for ST1 paper" }));
  await user.click(await screen.findByRole("menuitem", { name: "Change kind" }));
  const dialog = await screen.findByRole("dialog", { name: "Change kind" });
  await user.selectOptions(within(dialog).getByLabelText("Kind"), "slides");
  expect(within(dialog).getByText(/paper details .* are removed/)).toBeInTheDocument();
  await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save" })).toBeEnabled());
  await user.click(within(dialog).getByRole("button", { name: "Save" }));

  await waitFor(() =>
    expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ kind: "slides" }),
  );
  expect(screen.queryByRole("dialog", { name: /Change ST1 paper/ })).not.toBeInTheDocument();
});
