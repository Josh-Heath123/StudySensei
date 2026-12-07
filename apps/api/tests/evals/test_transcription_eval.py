"""The transcription eval's scoring: pure functions on synthetic text (never course text)."""

import pytest

from evals.transcription.scoring import overall, redaction_counts, score_paper, year_and_sitting
from spikes.s2_pastpapers.metrics import KeyPart


def part(number: str, marks: float, page: int) -> KeyPart:
    return KeyPart(number, marks, page, "short", "Chapter", ())


def test_key_labels_map_to_year_and_sitting() -> None:
    assert year_and_sitting("ST1 2016") == (2016, "test_1")
    assert year_and_sitting(" ST2 2023 ") == (2023, "test_2")
    with pytest.raises(ValueError):
        year_and_sitting("Exam 2016")


def test_only_parts_on_transcribed_pages_are_scored() -> None:
    parts = [part("1.1", 3, 1), part("1.2", 2, 1), part("2.1", 5, 2), part("3", 4, 3)]
    texts = {
        1: "1.1) Name one invented thing. (3)\n1.2) Name another. [5]",
        2: "2.1) Describe a made-up idea. (5)",
    }
    score = score_paper(parts, texts)
    assert score == {
        "pages": 2,
        "parts": 3,
        "labels_found": 3,
        "marks_found": 2,
        "missed_labels": [],
        "missed_marks": ["1.2"],
    }


def test_a_missing_label_is_reported_by_its_number() -> None:
    score = score_paper([part("4.2", 6, 1)], {1: "Something about four (6)"})
    assert score["labels_found"] == 0 and score["missed_labels"] == ["4.2"]
    assert score["marks_found"] == 1


def test_no_transcribed_pages_scores_nothing() -> None:
    assert score_paper([part("1", 2, 1)], {})["parts"] == 0


def test_overall_adds_up_the_papers() -> None:
    papers = {
        "A": {"pages": 2, "parts": 11, "labels_found": 11, "marks_found": 10},
        "B": {"pages": 0, "parts": 0, "labels_found": 0, "marks_found": 0},
    }
    assert overall(papers) == {
        "pages": 2,
        "parts": 11,
        "labels_found": 11,
        "marks_found": 10,
        "labels_pct": 100.0,
        "marks_pct": 90.9,
    }


def test_redactions_are_counted_per_token() -> None:
    texts = ["Examiner: [name] and [name]", "Ask [id] at [email].", "Nothing here"]
    assert redaction_counts(texts) == {"[name]": 2, "[id]": 1, "[email]": 1}
