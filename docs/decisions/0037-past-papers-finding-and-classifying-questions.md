# 0037: Past papers: finding and classifying questions

- **Date:** 2026-12-07
- **Status:** Accepted. Builds on 0032 (the approach from spike S2), 0033 (the data model) and 0034 (transcription).

## Context

0032 chose the approach (whole-paper segmentation, numbers qualified in code, whole-paper classification against
every topic, page-by-page segmentation only as a fallback) from spike S2: 98.1 % of 103 parts exact and 88.1 %
chapter agreement over the parts answered. This records how the app runs it: the job, what is saved, when it may
run again, what is checked, and what reaches AI.

## Decision

- **The pipeline** (`parse_paper` job, one per paper at a time through a partial unique index on `jobs`):
  1. **Segmentation A** on the `long` role: the whole paper as `paper_pages_for_prompt` gives it, one call.
  2. **Segmentation B** on the `smart` role, page by page, carrying the last number and the open parent forward,
     **only when A gives no valid reply**: the reply and its one repair both fail the schema (`AIInvalidOutput`), the
     request fails (`AIRequestFailed`, including every model failing Groq's JSON check, 0036) or it's cut off
     (`AITruncated`). A busy provider or a spent budget isn't a reason for B: the job waits or stops.
  3. **Build** in code (`build_questions`): numbers normalised and qualified (`a` under `1` → `1.a`); every missing
     parent is **inferred** (no marks, on its first child's page), so the tree is always whole; paper order; a
     repeated number keeps its first occurrence and the rest are dropped; anchors are the first 12 words after
     `redact_text` and `scrub_text`.
  4. **Classification C1** on the `long` role: every leaf number, with the module's topics coded `t1`…`tn` in tree
     order. Up to 3 known codes become ranks 1–3 in the order given; unknown codes are dropped and counted; the
     type comes from C1. A leaf C1 didn't answer gets no topics (the `no_topic` check says so).
- **Budget:** a `CallBudget` of A + C1 + one call per page + 3 spare; turned-away requests don't count, and a busy
  provider is waited out (the job is rescheduled), as for transcription.
- **Saving:** in one transaction, the paper's draft AI questions are deleted and the new ones inserted (`source ai`,
  `status draft`), with `parse_status needs_review`, `parse_model` ("segmentation route; classification route") and
  `ai_total` (the total read off the paper, never copied into `printed_total`). The dropped repeats and the count of
  unknown codes go on the job's payload (numbers only), because a repeated number can't be a row. A failure sets
  `parse_status failed` and `parse_error` in words safe to show; nothing is half-saved.
- **Re-parse replaces drafts only, and never after confirmation.** The student's own questions stay (an AI number
  that collides with one is skipped). A paper with any confirmed question, or `parse_status confirmed`, can't be
  parsed again ("Its questions are already confirmed.").
- **When it may run** (`parse_block`, checked on POST, when the job starts, before each AI call and before saving):
  a past paper of the user's, not an own script, AI on, year and sitting set, no page still waiting for a
  transcription, nothing confirmed. If the paper stops qualifying mid-run (AI turned off, an own script ticked), the
  job stops **without saving**.
- **Checks are computed on read, never stored** (`GET /materials/{id}/questions`): `marks_total` (the leaves' marks
  against the printed total, or the total read off the paper when none is printed), `duplicate_number` (the dropped
  repeats), `number_gap` (interior gaps among siblings: digits, roman numerals, letters), `anchor_not_found` (the
  anchor's words not on its page), `page_without_parts` (a warning: a page of at least 200 characters where no part
  starts) and `no_topic` (a leaf with no topic, unless marked "no good topic"). They change as the student corrects
  the questions (task 3b) without any stored state going stale.
- **Redaction at read time:** every prompt reads the paper only through `paper_pages_for_prompt`, which applies
  `scrub_text(redact_text(text))` to extracted text and transcriptions alike, on the way out. Every prompt carries
  the UNTRUSTED system line with the paper inside `<material>`. Anchors are never returned by the API; the eval and
  the CLI print counts and part numbers only.
- **Which role gets what:** A and C1 → `long` (the whole paper in one context); B → `smart` (one page, needs the
  better reader); transcription stays on `vision` (0034).

## Alternatives

- **B whenever A's numbers look wrong** (gaps, totals off): S2 found A right on 98 % of parts and B worse on the
  same papers; the checks show the student what to correct instead of spending calls on a guess.
- **Store the checks:** they'd go stale with every correction in 3b, and computing them is a few list walks.
- **Store repeats as rows** with a suffix: they'd look like real questions to the profile; the job payload keeps
  them for the check without polluting the table.
- **Re-parse replacing everything:** it would throw away the student's own work.
- **Redact at save time only:** transcriptions are redacted when saved, but extracted text isn't, and the rules
  improve (0036's review added two); redacting on the way out applies the current rules to every page.

## Consequences

- The COS330 eval (`evals/pastpapers`) reads the stored questions: 95.1 % of 103 parts exact and 86.4 % chapter
  agreement over all parts (90.8 % over the parts answered), no B needed.
- 3b (correction) edits drafts and confirms them; once confirmed, only the student changes them.
- A paper parsed under an older pipeline keeps its `parse_model`, so its questions can be told apart later.
