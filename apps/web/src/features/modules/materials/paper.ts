import type { components } from "@/lib/api/schema";

export type Sitting = components["schemas"]["PastPaperOut"]["sitting"] & string;
export type PaperSummary = components["schemas"]["PastPaperSummary"];

/** The sitting as the student picks it. */
export const SITTING_LABELS: Record<Sitting, string> = {
  test_1: "Semester test 1",
  test_2: "Semester test 2",
  test_3: "Semester test 3",
  exam: "Exam",
  supplementary: "Supplementary",
  other: "Other",
};

export const SITTINGS = Object.keys(SITTING_LABELS) as Sitting[];

/** The sitting in a chip, short. */
const SITTING_SHORT: Record<Sitting, string> = {
  test_1: "Test 1",
  test_2: "Test 2",
  test_3: "Test 3",
  exam: "Exam",
  supplementary: "Supplementary",
  other: "Other sitting",
};

export const OWN_SCRIPT_HINT = "Your own scripts are never sent to AI or parsed.";
export const LEAVE_OUT_HINT =
  "Leave out any page with someone's answers, marks or name. Left-out pages are never sent to AI or parsed.";

/** "Test 1 · 2017", or null while the year or the sitting is missing. */
export function paperChip(paper: Pick<PaperSummary, "year" | "sitting">): string | null {
  if (paper.year === null || paper.sitting === null) return null;
  return `${SITTING_SHORT[paper.sitting]} · ${paper.year}`;
}

export function leftOutText(count: number): string {
  if (count === 0) return "No pages left out";
  return count === 1 ? "1 page left out" : `${count} pages left out`;
}

/** The year typed in a field: a number, null when empty, or an error to show. */
export function parseYear(text: string): { value: number | null } | { error: string } {
  const trimmed = text.trim();
  if (trimmed === "") return { value: null };
  const year = Number(trimmed);
  if (!Number.isInteger(year) || year < 1990 || year > 2100) {
    return { error: "Enter a year from 1990 to 2100." };
  }
  return { value: year };
}

/** The printed total typed in a field: positive, at most one decimal (e.g. 50 or 37.5). */
export function parseTotal(text: string): { value: number | null } | { error: string } {
  const trimmed = text.trim();
  if (trimmed === "") return { value: null };
  if (!/^\d{1,4}(\.\d)?$/.test(trimmed) || Number(trimmed) <= 0) {
    return { error: "Enter the total printed on the paper, such as 50 or 37.5." };
  }
  return { value: Number(trimmed) };
}
