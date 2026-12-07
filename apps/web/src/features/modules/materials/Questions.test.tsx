import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { mockApi } from "@/test/mockApi";
import { renderApp } from "@/test/render";

import { aModule, aTopicMap, someQuestions } from "../fixtures";
import type { Material, PastPaper } from "./api";
import { NOT_YET_COUNTED, PARSE_CONSENT, type Question, type Questions } from "./finding";

function aMaterial(overrides: Partial<Material> = {}): Material {
  return {
    id: "mat1",
    module_id: "m1",
    kind: "past_paper",
    title: "ST1 paper",
    original_filename: "ST1 paper.pdf",
    content_type: "application/pdf",
    size_bytes: 1024,
    sha256: "a".repeat(64),
    page_count: 2,
    scanned_page_count: 0,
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
  printed_total: 10,
  excluded_pages: [],
  own_submission: false,
  parse_status: "not_parsed",
  question_count: 0,
};

function aQuestion(overrides: Partial<Question> = {}): Question {
  return {
    id: "q1",
    number: "1",
    parent_id: null,
    marks: 5,
    page: 1,
    type: "recall",
    status: "draft",
    source: "ai",
    no_good_topic: false,
    topics: [{ topic_id: "t1", name: "Invented topic", rank: 1 }],
    ...overrides,
  };
}

const FOUND: Partial<Questions> = {
  parse_status: "needs_review",
  printed_total: 10,
  marks_sum: 9,
  questions: [
    aQuestion({ id: "q1", number: "1", marks: 5 }),
    aQuestion({ id: "q2", number: "2", marks: null, type: null, topics: [] }),
    aQuestion({ id: "q3", number: "2.a", parent_id: "q2", marks: 4, page: 2, type: "apply" }),
  ],
  checks: [
    {
      kind: "marks_total",
      level: "problem",
      numbers: [],
      pages: [],
      leaf_total: 9,
      expected: 10,
      source: "printed",
    },
    {
      kind: "number_gap",
      level: "problem",
      numbers: ["2.b", "3"],
      pages: [],
      leaf_total: null,
      expected: null,
      source: null,
    },
    {
      kind: "page_without_parts",
      level: "warning",
      numbers: [],
      pages: [3],
      leaf_total: null,
      expected: null,
      source: null,
    },
  ],
};

function serve(routes: Parameters<typeof mockApi>[0] = {}) {
  return mockApi({
    "GET /modules/:id": () => aModule(),
    "GET /sessions/active": () => null,
    "GET /modules/:id/materials": () => [aMaterial()],
    "GET /modules/:id/topic-map": () => aTopicMap(),
    "GET /modules/:id/topic-map/materials": () => [],
    "GET /materials/:id/paper": () => PAPER,
    "GET /materials/:id/pages": () => [],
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

async function openQuestions() {
  renderApp("/modules/m1?tab=materials");
  const user = userEvent.setup();
  const row = await screen.findByRole("listitem", { name: "ST1 paper" });
  await user.click(within(row).getByRole("button", { name: "Actions for ST1 paper" }));
  await user.click(await screen.findByRole("menuitem", { name: "Paper details" }));
  const dialog = await screen.findByRole("dialog", { name: "Paper details" });
  const section = await within(dialog).findByRole("region", { name: "Questions" });
  return { user, section };
}

test("a paper that can't be parsed yet says why and offers no button", async () => {
  serve({
    "GET /materials/:id/questions": () =>
      someQuestions({ blocked: "Transcribe its scanned pages first." }),
  });
  const { section } = await openQuestions();

  expect(within(section).getByText("Transcribe its scanned pages first.")).toBeInTheDocument();
  expect(within(section).queryByRole("button")).not.toBeInTheDocument();
  expect(within(section).queryByText(PARSE_CONSENT)).not.toBeInTheDocument();
});

test("Find questions says where the text goes, then shows it's finding them", async () => {
  let current = someQuestions();
  const { calls } = serve({
    "GET /materials/:id/questions": () => current,
    "POST /materials/:id/parse": () => (current = someQuestions({ job: "queued" })),
  });
  const { user, section } = await openQuestions();

  expect(within(section).getByText(PARSE_CONSENT)).toBeInTheDocument();
  await user.click(within(section).getByRole("button", { name: "Find questions" }));

  expect(await within(section).findByRole("status")).toHaveTextContent("Finding questions…");
  expect(calls.filter((c) => c.method === "POST" && c.path.endsWith("/parse"))).toHaveLength(1);
  expect(within(section).queryByRole("button")).not.toBeInTheDocument();
});

test("while running it says so and polls until the questions are there", async () => {
  let polls = 0;
  serve({
    "GET /materials/:id/questions": () =>
      ++polls < 2
        ? someQuestions({ job: "running", parse_status: "parsing" })
        : someQuestions(FOUND),
  });
  const { section } = await openQuestions();

  expect(within(section).getByRole("status")).toHaveTextContent("Finding questions…");
  expect(
    await within(section).findByRole("list", { name: "Questions found" }, { timeout: 5000 }),
  ).toBeInTheDocument();
});

test("a failed parse shows the error and Try again", async () => {
  let current = someQuestions({
    job: "failed",
    parse_status: "failed",
    parse_error: "The AI couldn't split this paper into questions. Try again.",
  });
  const { calls } = serve({
    "GET /materials/:id/questions": () => current,
    "POST /materials/:id/parse": () => (current = someQuestions({ job: "queued" })),
  });
  const { user, section } = await openQuestions();

  expect(within(section).getByRole("alert")).toHaveTextContent(
    "The AI couldn't split this paper into questions. Try again.",
  );
  await user.click(within(section).getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
  expect(await within(section).findByText("Finding questions…")).toBeInTheDocument();
});

test("found questions are listed read-only, children indented, with marks and checks", async () => {
  serve({ "GET /materials/:id/questions": () => someQuestions(FOUND) });
  const { section } = await openQuestions();

  expect(within(section).getByText("Marks add up to 9 of 10 printed")).toBeInTheDocument();
  const items = within(within(section).getByRole("list", { name: "Questions found" })).getAllByRole(
    "listitem",
  );
  expect(items.map((li) => li.textContent)).toEqual([
    "15 marks · page 1 · Recall · Invented topic",
    "2page 1",
    "2.a4 marks · page 2 · Apply · Invented topic",
  ]);
  expect(items[2]).toHaveStyle({ paddingLeft: "1.25rem" });
  expect(items[0]).toHaveStyle({ paddingLeft: "0rem" });
  const checks = within(
    within(section).getByRole("list", { name: "Things to check" }),
  ).getAllByRole("listitem");
  expect(checks.map((li) => li.textContent)).toEqual([
    "The marks add up to 9, not the 10 printed.",
    "Missing from the numbering: 2.b, 3.",
    "No question starts on page 3 (fine for a cover or memo page).",
  ]);
  expect(within(section).getByText(NOT_YET_COUNTED)).toBeInTheDocument();
  expect(within(section).queryByRole("button")).not.toBeInTheDocument();
  expect(within(section).queryByRole("textbox")).not.toBeInTheDocument();
});

test("with nothing printed, the total read off the paper is used", async () => {
  serve({
    "GET /materials/:id/questions": () =>
      someQuestions({ ...FOUND, printed_total: null, ai_total: 48, marks_sum: 48, checks: [] }),
  });
  const { section } = await openQuestions();

  expect(
    within(section).getByText("Marks add up to 48 of 48 read from the paper"),
  ).toBeInTheDocument();
  expect(within(section).queryByRole("list", { name: "Things to check" })).not.toBeInTheDocument();
});
