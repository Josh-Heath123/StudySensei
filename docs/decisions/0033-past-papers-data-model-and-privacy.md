# 0033: Past papers: data model and privacy

- **Date:** 2026-12-07
- **Status:** Accepted. Builds on 0002 (free tiers: nothing personal in prompts) and 0032 (the parsing approach).

## Context

Phase 6 task 1 stores a past paper's details and gives tasks 2 and 3 somewhere to put its questions. Past papers are
the riskiest material the app holds: in spike S2, 3 of 8 papers were someone's marked online submission on every page
and one had 13 pages of handwritten marked answers. Until now the only guard was `allow_ai`, a switch the student has to
remember, and the review of #53 found two more gaps: tutor retrieval could hand out chunks of past papers (marked
scripts included) whenever `allow_ai` was on, and titles, which go into prompts, default to the file name's stem, which
can carry a student number.

## Decision

### Tables (migration 0029)

- **`past_papers`, 1:1 with a material of kind `past_paper`**, keyed by `material_id` (no separate `id`; it uses
  `Base` with its own `created_at` and `updated_at`, since `TimestampedBase` adds an `id` key). Composite FKs to
  `materials` through `(material_id, user_id)` and `(material_id, module_id)`, ON DELETE CASCADE. Columns: `year`
  (1990–2100), `sitting`, `printed_total` (> 0), `excluded_pages`, `own_submission`, `parse_status`. The migration
  backfills a row for every existing past paper. Uploading or patching a material to past paper makes its row in the
  same transaction; changing the kind away deletes it, and its questions with it.
- **`sitting` is an enum:** `test_1`, `test_2`, `test_3`, `exam`, `supplementary`, `other`. The profile (task 4) groups
  by sitting, so it has to be countable; "Other" covers the rest.
- **`excluded_pages` is a `SMALLINT[]`**, stored sorted and without repeats, each page between 1 and the page count (any
  page from 1 while the count isn't known). Not rows referencing `material_pages`: re-extraction replaces a material's
  pages, and an FK cascade would silently drop the exclusions and make those pages sendable again.
- **`past_questions`**: number (the full path, "2.a"), marks, page, anchor (first words: stored in the database only,
  never logged, never in eval results or PR text), type, position, source, status, `no_good_topic`. A parent is always
  on the same paper: a composite self-FK through `(parent_id, material_id)`. **`past_question_topics`**: up to three
  ranked topics, from the question's module (composite FKs through `module_id`, and to the question through `user_id`).

### Own scripts

`own_submission` ("this is my own answered script") turns `allow_ai` off in the same transaction and resets
`parse_status` to `not_parsed`; a check constraint keeps an own script `not_parsed`. While it's on, turning AI on is a
422 ("This is your own submission. It's never sent to AI."). Turning it off leaves AI off: the student turns it on.

### Which way a paper reaches AI

Past papers, tests and assignments (`ASSESSMENT_KINDS` in `app/ai/sources.py`) reach AI **only through the paper
pipeline**, `material_pages_for_prompt`, never as tutor or practice sources:

- `chunks_for_prompt` and `first_chunks_on_pages` leave those kinds out **in the query**, beside the `allow_ai` filter.
  Search and the viewer still show them; only prompts lose them. (Practice already read learning kinds only.)
- `material_pages_for_prompt` refuses an own script (`Invalid`), and leaves a paper's excluded pages out entirely (not
  as empty pages). Both checks are in its query, like `allow_ai`, so a flag changed meanwhile still holds.

### Titles

`scrub_title` removes runs of 7 or more digits with an optional leading letter (`u12345678`, `12345678`) and any
whitespace-delimited run holding an "@", then collapses the spaces left behind. A title without such tokens is returned
unchanged; the function is idempotent (Hypothesis properties). It's applied to every title `sources.py` hands to a
prompt, and to the default title made from a file name at upload. A title the student types is stored as typed (and
still scrubbed on its way into a prompt).

## Alternatives considered

- **Columns on `materials`:** fewer joins, but six columns that are null for every other kind, and checks that would
  have to say "only when kind is past_paper". A separate table keeps `materials` generic and lets questions reference a
  paper row that exists exactly when the material is a past paper.
- **A free-text sitting:** "ST1", "Test 1", "Semester test 1" would count as three sittings in the profile.
- **FK rows for excluded pages:** see above; re-extraction would drop them silently, failing open.
- **Relying on `allow_ai` alone for past papers in the tutor:** the student would have to turn it off for every marked
  script; the default would fail open.

## Consequences

- A marked script uploaded as a test or assignment, with AI on, no longer reaches the tutor or practice. Tasks 2 and 3
  call `material_pages_for_prompt`, so they honour exclusions and own scripts with no checks of their own.
- Changing a past paper's kind deletes its questions; the UI asks first when there are any.
- Turning own script off and changing the kind away in the same request isn't special-cased: AI stays off until the
  student turns it on.
