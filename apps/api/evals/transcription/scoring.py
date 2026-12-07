"""Pure scoring for the transcription eval (unit-tested; no database, no course text).

For each key part on a transcribed page, whether its label and its marks appear in that page's
transcription, with spike S2's ``label_found`` and ``marks_found``. Only numbers come out.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any

from spikes.s2_pastpapers.metrics import KeyPart, label_found, marks_found, pct

_KEY_LABEL = re.compile(r"^ST(\d)\s+(\d{4})$")
REDACTION_TOKENS = ("[name]", "[id]", "[email]")


def year_and_sitting(label: str) -> tuple[int, str]:
    """The key's paper label ("ST1 2016") as the app's (year, sitting): (2016, "test_1")."""
    found = _KEY_LABEL.match(label.strip())
    if found is None:
        raise ValueError(f"Not a semester-test label: {label!r}")
    return int(found.group(2)), f"test_{found.group(1)}"


def score_paper(parts: Sequence[KeyPart], texts: Mapping[int, str]) -> dict[str, Any]:
    """``texts``: page number → transcription, for the transcribed pages only. A part counts
    when its page is among them; ``missed_labels`` and ``missed_marks`` hold part numbers."""
    on_pages = [p for p in parts if p.page in texts]
    missed_labels = [p.number for p in on_pages if not label_found(texts[p.page], p.number)]
    missed_marks = [p.number for p in on_pages if not marks_found(texts[p.page], p.marks)]
    return {
        "pages": len(texts),
        "parts": len(on_pages),
        "labels_found": len(on_pages) - len(missed_labels),
        "marks_found": len(on_pages) - len(missed_marks),
        "missed_labels": missed_labels,
        "missed_marks": missed_marks,
    }


def overall(papers: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    totals = {
        name: sum(int(p[name]) for p in papers.values())
        for name in ("pages", "parts", "labels_found", "marks_found")
    }
    return totals | {
        "labels_pct": pct(totals["labels_found"], totals["parts"]),
        "marks_pct": pct(totals["marks_found"], totals["parts"]),
    }


def redaction_counts(texts: Sequence[str]) -> dict[str, int]:
    """How many times each redaction token appears across the stored texts."""
    return {token: sum(t.count(token) for t in texts) for token in REDACTION_TOKENS}
