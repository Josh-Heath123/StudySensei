# 0034: Past papers: transcription of scanned pages

- **Date:** 2026-12-07
- **Status:** Accepted. Builds on 0002 (free tiers: nothing personal in prompts), 0007 and 0008 (bounded AI jobs),
  0032 (the parsing approach) and 0033 (the data model and privacy). Replaces one consequence of 0033 (an own script's
  change of kind).

## Context

Spike S2 (ADR 0032) found that most COS330 past papers are scans: a page with no text layer, or only a title over a
scanned image, can't be segmented until a vision model reads it. Transcription v2 got every label and every mark of
the key's parts on the transcribed pages (59 of 59 each). Phase 6 task 2 brings that into the app as an opt-in step the
student starts per paper, after reviewing the paper's details. Pages are sent as images to free tiers that may keep what
they're sent, so what may go, and when, matters more than anything else here.

The review of #54 found three gaps this task also closes: an own script lost its protection when its kind changed away
from past paper (its `past_papers` row, and the flag with it, was deleted); `merge_topics` put material titles into its
prompt unscrubbed; and page text, which goes to AI whole, could quote a student number (a study guide did).

## Decision

### Which pages, and when (`app/ai/sources.py`)

- **A page needs transcription** when it has no text layer (`is_scanned`) or fewer than 200 characters of one
  (`NEARLY_EMPTY_CHARS`: a title over a scanned image). `needs_transcription` moved from the spike into
  `app/services/past_papers/transcription.py`; the extraction's `is_scanned` flag is unchanged.
- **`transcribable_pages(session, material_id, *, user_id)`** decides, in one query like `allow_ai`, which pages may be
  sent: the material is the user's past paper with AI on, it isn't an own script, its **year and sitting are both set**,
  and the page needs transcription, isn't left out and has no transcription yet. Year and sitting are the "reviewed"
  gate: they're entered in Paper details, the same dialog where pages with someone's answers, marks or name are left
  out, so a paper nobody has looked at sends nothing.
- **`transcription_block`** says why the list is empty, as a code the API returns: `nothing_to_do` when no page is
  waiting (none scanned, all left out or done), otherwise the paper's own reason, `own_script`, then `ai_off`, then
  `details_missing`.

### Storage (migration 0030)

- **`page_transcriptions`**, keyed by `(material_id, page_number)`, with composite FKs to `materials` through
  `(material_id, user_id)` and `(material_id, module_id)`, ON DELETE CASCADE; `text`, `model`, `prompt_version`.
- **No FK to `material_pages`**, deliberately: re-extraction replaces a material's pages, and a cascade would delete
  transcriptions that cost AI calls (the same reasoning as `excluded_pages` in 0033).
- **One pending transcription per paper:** a partial unique index on `jobs ((payload ->> 'material_id'))` for
  `transcribe_pages` jobs that are queued or running. A second start is a 409, decided by the database.

### The job (`transcribe_pages`)

- Queued from Paper details ("Transcribe N pages", after a confirmation that shows the count, a thumbnail of each page
  and where the images go) or by the CLI. At most `TRANSCRIBE_MAX_PAGES` pages (40) per run, with a `CallBudget` of one
  call per page plus three spare across the job's retries; requests turned away before running don't count (ADR 0008).
- **Each page is checked again just before its call, and again after it:** a page left out (or done) meanwhile is
  skipped or its reply dropped, and the job stops when the paper no longer qualifies (AI off, own script ticked, details
  cleared, kind changed, deleted).
- The page is rendered with pypdfium2 at 1,600 px wide (an image material is its own single page, only scaled down),
  and sent in one `complete_text` call on the `vision` role with the spike's transcription prompt v2
  (`prompt_version` 2), purpose `past_paper_transcribe`. Nothing about the student is in the prompt: not even the
  paper's title.
- Each page is saved as soon as it's read, so a failed or stopped run keeps what it finished and "Try again" continues.

### Images are not masked

The spike painted printed staff names out of page images. The app doesn't: a lecturer's or examiner's name printed on a
paper is course information, not the student's personal data, and automatic masking would need a model to find names
first. What must never go is someone's answers, marks or name, and those pages are the student's to leave out:
`transcribable_pages` enforces the exclusions, the own-script flag and the year-and-sitting gate in its query, and the
confirmation shows every page before it's sent.

### Redaction and scrubbing before storage

A transcription is stored after `redact_text` and then `scrub_text`, so neither a prompt in task 3 nor the viewer ever
sees what they remove. `redact_text` (moved from the spike, broadened tests first):

- a line labelled Examiner(s), Internal or External examiner, Moderator, Lecturer or Invigilator (a colon, a tab or a
  wide gap after the label) keeps the label and loses the rest of the line;
- when such a label has nothing after it, the next line goes too if it holds only a name, with or without a title;
- titled names anywhere ("Prof A. B. Name", "Dr Name"), now also in capitals ("PROF J SMITH"). In capitals an initial
  is required except after PROF, so "DR SITE" and "MS WORD" stay.

### `scrub_text` on everything `sources.py` returns for a prompt

`scrub_text` replaces a letter followed by 7 or more digits, as one token (`u12345678`), with `[id]`, and an email
address with `[email]`. Bare digit runs stay: course text is full of numbers. A text without either comes back
unchanged, and the function is idempotent (Hypothesis properties). It's applied to `SourceChunk.text`,
`SourcePage.text` and `paper_pages_for_prompt`'s pages. `merge_topics` now sends titles through `scrub_title`.

### Task 3's only way in: `paper_pages_for_prompt`

The same refusals and exclusions as `material_pages_for_prompt` (an own script or AI off is `Invalid`; left-out pages
are not returned at all), `NotFound` unless it's the user's past paper, and each page's text is its transcription when
it has one, otherwise its extracted text, through `scrub_text`. A page that needs transcription and has none comes back
empty with `is_scanned` true, so task 3 can tell the paper isn't fully read.

### An own script keeps its protection through a kind change

Changing the kind away from past paper while `own_submission` is on is a 409: "This is marked as your own script.
Untick that in Paper details first." Its row, the flag and `allow_ai` off all stay. This replaces 0033's consequence
that the change "isn't special-cased".

## Alternatives considered

- **Overwriting `material_pages.text` with the transcription:** search and the topic map would pick it up for free, but
  re-extraction would silently destroy paid-for text, the viewer couldn't tell the student which text an AI wrote, and
  a later, better prompt couldn't be told apart from the extraction. A separate table keeps the two apart; indexing
  transcriptions for search is a later task.
- **Masking images automatically:** would need a model to find names before sending (a second call per page, itself
  sending the image), and it would still miss handwriting. Leaving pages out is the student's decision, made where they
  can see every page.
- **Transcribing every page:** pages with a good text layer read better from it than from an image, and each page is a
  free-tier request; 59 of 59 labels and marks came from transcribing only the pages that need it.

## Consequences

- Nothing is sent until the student has entered a paper's year and sitting, and every page is shown before it goes.
- Task 3 reads papers through `paper_pages_for_prompt` only, and gets exclusions, own scripts, transcriptions and
  scrubbing with no checks of its own.
- A paper re-uploaded or re-extracted keeps its transcriptions; deleting the material deletes them.
- A student who wants to recategorise an own script unticks it first (AI stays off until they turn it on).
