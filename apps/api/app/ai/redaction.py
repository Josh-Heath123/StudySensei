"""Staff names out of a past paper's text before it's stored or sent (ADRs 0034, 0037).

Pure functions with no imports from the app, so ``app.ai.sources`` can apply them on the way
out as well as the transcription job on the way in.
"""

import re

REDACTED = "[name]"
_TITLE = r"(?:Prof|Professor|Dr|Mr|Mrs|Ms|Miss)\.?"
_NAME = r"(?:\s+(?:[A-Z]\.\s*)*[A-Z][a-z'\-]+){1,3}"
_INITIALS = r"(?:\s+(?:[A-Z]\.?\s*){1,3})?"
STAFF_NAME = re.compile(rf"\b{_TITLE}{_INITIALS}{_NAME}")
# In capitals: "PROF J SMITH", "DR J. DOE", "PROF SMITH". Without an initial only after PROF,
# so "DR SITE" (disaster recovery) and "MS WORD" stay.
_CAPS_SURNAME = r"(?:[ \t]+[A-Z][A-Z'\-]+){1,3}\b"
_CAPS_INITIALS = r"(?:[ \t]+[A-Z]\.?(?=[ \t]))+"
STAFF_NAME_CAPS = re.compile(
    rf"\b(?:(?:PROF|PROFESSOR|DR|MRS|MR|MS|MISS)\.?{_CAPS_INITIALS}|PROF(?:ESSOR)?\.?)"
    rf"{_CAPS_SURNAME}"
)
# A mixed-case title, then initials (required), then a surname in capitals: "Prof AB SMITH",
# "Dr C. JONES". Without an initial it isn't caught, so "Dr SITE" stays.
_INITIAL_GROUP = r"(?:[A-Z]{1,3}\.?|(?:[A-Z]\.[ \t]*){1,3})"
STAFF_NAME_MIXED_CAPS = re.compile(
    rf"\b{_TITLE}(?:[ \t]+{_INITIAL_GROUP}(?=[ \t]))+(?:[ \t]+[A-Z][A-Z'\-]+){{1,3}}\b"
)
_LABEL = (
    r"(?:(?:internal|external|first|second)[ \t]+)?"
    r"(?:examiner|moderator|lecturer|invigilator)s?"
)
# A label at the start of a line, then a colon, a tab or a wide gap (a table cell).
LABEL_LINE = re.compile(rf"(?im)^([ \t]*{_LABEL}(?:[ \t]*:|\t|[ \t]{{2,}})[ \t]*)(.*)$")
# A line holding only names: each an optional title and one to four capitalised words or
# initials, joined by commas, "and" or "&".
_ONE_NAME = r"(?:(?:Prof|Professor|Dr|Mr|Mrs|Ms|Miss)\.?\s+)?(?:[A-Z][A-Za-z'\-]*\.?\s*){1,4}"
NAME_ONLY = re.compile(rf"^{_ONE_NAME}(?:(?:,|\band\b|&)\s*{_ONE_NAME})*$")


# A list marker at the start of a line: "1.", "2)", "-", a bullet.
LIST_MARKER = re.compile(r"^([ \t]*(?:\d{1,2}[.)]|[-•*])[ \t]+)(.*)$")


def _is_name_only(line: str) -> bool:
    stripped = line.strip()
    return (
        bool(stripped)
        and NAME_ONLY.match(stripped) is not None
        and not any(ch.isdigit() for ch in stripped)
    )


def redact_text(text: str) -> str:
    """Staff names out of a page's text, before it's stored or sent.

    - A line labelled Examiner(s), Internal/External examiner, Moderator, Lecturer or
      Invigilator keeps its label and loses the rest; with nothing after the label, the next
      line goes too when it's only a name.
    - After a labelled line, each following line that holds only a list marker and a name
      ("2. Thandi Mokoena", "- J Doe") keeps its marker and loses the name; the first line
      that doesn't ends the list.
    - Titled names anywhere ("Prof A. B. Name", "Dr Name", "PROF J SMITH", "Prof AB SMITH").
    """
    lines = text.split("\n")
    out: list[str] = []
    redact_next = False  # an empty label: the next line goes when it's only a name
    in_list = False  # after a labelled line: marker-and-name lines go
    for line in lines:
        listed = LIST_MARKER.match(line)
        if (redact_next or in_list) and listed is not None and _is_name_only(listed.group(2)):
            out.append(f"{listed.group(1)}{REDACTED}")
            redact_next, in_list = False, True
            continue
        if redact_next and _is_name_only(line):
            out.append(REDACTED)
            redact_next, in_list = False, True
            continue
        redact_next = in_list = False
        labelled = LABEL_LINE.match(line)
        if labelled is not None:
            if labelled.group(2).strip():
                line = f"{labelled.group(1)}{REDACTED}"
                in_list = True
            else:
                redact_next = True
        out.append(line)
    redacted = "\n".join(out)
    redacted = STAFF_NAME_CAPS.sub(REDACTED, redacted)
    redacted = STAFF_NAME_MIXED_CAPS.sub(REDACTED, redacted)
    return STAFF_NAME.sub(REDACTED, redacted)
