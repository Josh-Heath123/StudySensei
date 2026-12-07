import type { components } from "@/lib/api/schema";

export type Transcription = components["schemas"]["TranscriptionOut"];
export type TranscriptionBlock = NonNullable<Transcription["blocked"]>;

/** Shown in the confirm dialog, before any page is sent. */
export const TRANSCRIBE_CONSENT =
  "These pages are sent as images to Google Gemini (or Groq if Gemini is busy) on their free tiers, which may keep what they're sent. Leave out any page with someone's answers, marks or name before you go on.";

/** Why no page may be sent, in plain words. */
export const BLOCKED_TEXT: Record<TranscriptionBlock, string> = {
  details_missing:
    "Add the year and sitting first, and leave out any page with someone's answers, marks or name.",
  ai_off: "Turn on Allow AI for this paper to transcribe its scanned pages.",
  own_script: "This is your own script. It's never sent to AI.",
  nothing_to_do: "No scanned pages are left to transcribe.",
};

export const pagesText = (count: number) => (count === 1 ? "1 page" : `${count} pages`);

/** A page with no text layer, or too little of one (the API's rule, ADR 0034). */
export const NEARLY_EMPTY_CHARS = 200;
export const needsTranscription = (page: { is_scanned: boolean; char_count: number }) =>
  page.is_scanned || page.char_count < NEARLY_EMPTY_CHARS;

export const isTranscribing = (t: Pick<Transcription, "status"> | undefined) =>
  t?.status === "queued" || t?.status === "running";

/** "Transcribing: 3 of 9 pages", counting pages done so far against all to do. */
export function progressText(t: Pick<Transcription, "pages_done" | "pages_needed">): string {
  const done = t.pages_done.length;
  const total = done + t.pages_needed.length;
  return `Transcribing: ${done} of ${pagesText(total)}`;
}

/** Whether the Scanned pages section has anything to say. */
export const hasScannedPages = (t: Transcription) =>
  t.pages_needed.length > 0 || t.pages_done.length > 0 || t.blocked !== "nothing_to_do";
