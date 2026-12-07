"""The past-paper eval's scoring, on invented parts: unanswered parts count against agreement."""

from evals.pastpapers.scoring import add_scores, classification_summary
from spikes.s2_pastpapers.metrics import (
    ClassificationScore,
    Classified,
    KeyPart,
    score_classification,
)

KEY = [
    KeyPart("1.a", 2, 1, "recall", "Alpha", ("Alpha one",)),
    KeyPart("1.b", 3, 1, "apply", "Alpha", ("Alpha two",)),
    KeyPart("2", 5, 2, "explain", "Beta", (), weak=True),
    KeyPart("3", 5, 2, "explain", "Gamma", ()),
]


def test_agreement_is_over_all_parts_and_the_answered_figure_is_kept_beside_it() -> None:
    classified = {
        "1.a": Classified("1.a", "Alpha", ("Alpha one",), "recall"),
        "1.b": Classified("1.b", "Beta", (), "apply"),
        "2": Classified("2", "Beta", (), "recall"),
        # "3" unanswered
    }
    summary = classification_summary(score_classification(KEY, classified), KEY)

    assert summary["parts"] == 4
    assert summary["answered"] == 3
    assert summary["chapter_agree"] == 2
    assert summary["chapter_pct"] == 50.0
    assert summary["chapter_pct_answered"] == 66.7
    assert summary["type_agree"] == 2
    assert summary["strong_parts"] == 3
    assert summary["strong_answered"] == 2
    assert summary["strong_chapter_pct"] == 33.3


def test_scores_add_up_across_papers() -> None:
    total = ClassificationScore(0, 0, 0, 0, 0, 0, 0, 0)
    one = score_classification(
        KEY[:2], {"1.a": Classified("1.a", "Alpha", ("Alpha one",), "recall")}
    )
    two = score_classification(KEY[2:], {"3": Classified("3", "Gamma", (), "essay")})
    add_scores(total, one)
    add_scores(total, two)
    assert (total.parts, total.answered, total.chapter_agree, total.type_agree) == (4, 2, 2, 1)
