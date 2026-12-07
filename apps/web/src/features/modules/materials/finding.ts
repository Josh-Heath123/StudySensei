import type { components } from "@/lib/api/schema";

export type Questions = components["schemas"]["QuestionsOut"];
export type Question = components["schemas"]["QuestionOut"];
export type QuestionCheck = components["schemas"]["CheckOut"];

/** Shown beside "Find questions", before anything is sent (ADR 0037). */
export const PARSE_CONSENT =
  "The paper's text (left-out pages excluded) is sent to Google Gemini, or Groq if Gemini is busy, on their free tiers, which may keep what they're sent.";

export const NOT_YET_COUNTED = "Check and correct these before they count. (Coming next.)";

export const isParsing = (q: Pick<Questions, "job"> | undefined) =>
  q?.job === "queued" || q?.job === "running";

const num = (value: number) => (Number.isInteger(value) ? String(value) : value.toFixed(1));

/** "Marks add up to 50 of 50 printed", "… of 48 read from the paper", or just the sum. */
export function marksLine(q: Pick<Questions, "marks_sum" | "printed_total" | "ai_total">): string {
  const sum = num(q.marks_sum);
  if (q.printed_total != null) return `Marks add up to ${sum} of ${num(q.printed_total)} printed`;
  if (q.ai_total != null) return `Marks add up to ${sum} of ${num(q.ai_total)} read from the paper`;
  return `Marks add up to ${sum}`;
}

const list = (items: (string | number)[]) => items.join(", ");

/** A check as a short warning naming the numbers or pages it's about. */
export function checkText(check: QuestionCheck): string {
  switch (check.kind) {
    case "marks_total": {
      const from = check.source === "printed" ? "printed" : "read from the paper";
      return `The marks add up to ${num(check.leaf_total ?? 0)}, not the ${num(check.expected ?? 0)} ${from}.`;
    }
    case "duplicate_number":
      return `Listed more than once: ${list(check.numbers)}.`;
    case "number_gap":
      return `Missing from the numbering: ${list(check.numbers)}.`;
    case "anchor_not_found":
      return `Couldn't find where these start on their page: ${list(check.numbers)}.`;
    case "page_without_parts":
      return `No question starts on ${check.pages.length === 1 ? "page" : "pages"} ${list(check.pages)} (fine for a cover or memo page).`;
    case "no_topic":
      return `No topic yet: ${list(check.numbers)}.`;
  }
}

/** Each question's depth (0 for a root), from its parent chain. */
export function depths(questions: Pick<Question, "id" | "parent_id">[]): Map<string, number> {
  const parent = new Map(questions.map((q) => [q.id, q.parent_id]));
  const out = new Map<string, number>();
  for (const q of questions) {
    let depth = 0;
    let up = q.parent_id;
    while (up && depth < 10) {
      depth += 1;
      up = parent.get(up) ?? null;
    }
    out.set(q.id, depth);
  }
  return out;
}

export const TYPE_LABELS: Record<NonNullable<Question["type"]>, string> = {
  recall: "Recall",
  explain: "Explain",
  apply: "Apply",
  calculate: "Calculate",
  essay: "Essay",
};
