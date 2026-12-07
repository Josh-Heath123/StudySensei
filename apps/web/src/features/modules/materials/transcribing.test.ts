import { hasScannedPages, needsTranscription, pagesText, progressText } from "./transcribing";

const t = (needed: number[], done: number[], blocked: null | "nothing_to_do" = null) => ({
  pages_needed: needed,
  pages_done: done,
  blocked,
  status: "idle" as const,
  error: null,
});

test("progress counts pages done against everything to do", () => {
  expect(progressText(t([4, 5, 6, 7, 8, 9], [1, 2, 3]))).toBe("Transcribing: 3 of 9 pages");
  expect(progressText(t([2], []))).toBe("Transcribing: 0 of 1 page");
});

test("a page needs transcription when scanned or under 200 characters", () => {
  expect(needsTranscription({ is_scanned: true, char_count: 900 })).toBe(true);
  expect(needsTranscription({ is_scanned: false, char_count: 199 })).toBe(true);
  expect(needsTranscription({ is_scanned: false, char_count: 200 })).toBe(false);
});

test("a paper with nothing scanned has no section", () => {
  expect(hasScannedPages(t([], [], "nothing_to_do"))).toBe(false);
  expect(hasScannedPages(t([], [2], "nothing_to_do"))).toBe(true);
  expect(pagesText(1)).toBe("1 page");
});
