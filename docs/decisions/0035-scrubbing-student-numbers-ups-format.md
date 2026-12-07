# 0035: Scrubbing student numbers: UP's format

- **Date:** 2026-12-07
- **Status:** Accepted. Amends 0034 (the `scrub_text` pattern). `scrub_title` (0033) is unchanged.

## Context

ADR 0034's `scrub_text` replaced `\b[A-Za-z]\d{7,}\b` with `[id]`. The review of #55 found two problems with it:

- **It misses a number next to an underscore.** `\b` treats `_` as part of a word, so in `x_u12345678.pdf` there's no
  word boundary before the `u` and the number passes through unchanged. That's how a submission's file name looks,
  and how the course's study guide quotes one.
- **It catches hex.** Course slides are full of hashes, keys and addresses: a letter followed by seven or more digits
  (`f123456789`, `c12345678`) is far more often a hex fragment than a student number, and replacing it with `[id]`
  changes course content on its way to a prompt.

## Decision

`_STUDENT_NUMBER` in `app/ai/sources.py` is now `(?<![A-Za-z0-9])[uU]\d{8}(?!\d)`: the University of Pretoria's
format, `u` or `U` and exactly 8 digits, with anything but a letter or digit on either side. Underscores, dots,
brackets, dashes, slashes and spaces all count as separators, so `x_u12345678.pdf`, `u12345678_ST1`, `(u12345678)` and
`U12345678.` are scrubbed, while `f123456789`, `c12345678`, `au12345678`, `u1234567` and `u123456789` stay. Email
addresses are scrubbed as before.

Tests: examples for each case above, and Hypothesis properties that join course-like words with a u-number beside any
of `_ . ( ) - /` or a space and check none survives, that text without one is unchanged, and that the function is
idempotent.

## Alternatives

- **Keep the broad pattern and swap `\b` for a lookaround.** It would fix the underscore but keep replacing hex in
  slides, which the tutor and practice read through the same function.
- **Scrub every 8-digit run.** Course text is full of numbers (key sizes, round counts, dates); the `u` is what marks a
  student number.
- **Change `scrub_title` too.** A title is short and isn't course content; its broader removal (0033) costs nothing and
  stays.

## Consequences

- A student number in another university's format isn't scrubbed. StudySensei's only users so far are UP students;
  Phase 9's privacy centre should let a student give their own number (or numbers) to scrub, on top of this pattern.
- Hex-looking runs in course text reach prompts unchanged.
