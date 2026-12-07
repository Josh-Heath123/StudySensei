"""scrub_title: titles go into prompts, so student-number and email shapes never do (ADR 0033)."""

import re

from hypothesis import given
from hypothesis import strategies as st

from app.ai.sources import scrub_title
from app.services.materials import _title_from

SEVEN_DIGITS = re.compile(r"\d{7,}")

# Titles built from pieces that often hold the dangerous shapes, and arbitrary text.
pieces = st.sampled_from(
    ["u12345678", "12345678", "u1234567", "a@b.c", "x@", "@", "COS330", "ST1", "2017", " ", "_"]
)
titles = st.one_of(
    st.text(max_size=60),
    st.lists(st.one_of(pieces, st.text(max_size=8)), max_size=8).map("".join),
    st.lists(st.one_of(pieces, st.text(max_size=8)), max_size=8).map(" ".join),
)


def has_tokens(title: str) -> bool:
    return SEVEN_DIGITS.search(title) is not None or "@" in title


@given(titles)
def test_never_a_run_of_seven_digits_or_an_at(title: str) -> None:
    scrubbed = scrub_title(title)
    assert SEVEN_DIGITS.search(scrubbed) is None
    assert "@" not in scrubbed


@given(titles.filter(lambda t: not has_tokens(t)))
def test_a_title_without_such_tokens_is_unchanged(title: str) -> None:
    assert scrub_title(title) == title


@given(titles)
def test_idempotent(title: str) -> None:
    once = scrub_title(title)
    assert scrub_title(once) == once


def test_examples() -> None:
    assert scrub_title("u12345678 Assignment 1") == "Assignment 1"
    assert scrub_title("COS330 12345678 ST1 2017") == "COS330 ST1 2017"
    assert scrub_title("Notes from someone@example.com today") == "Notes from today"
    assert scrub_title("COS330 ST1 2017") == "COS330 ST1 2017"
    # Six digits is a short number, not a student number.
    assert scrub_title("Ref 123456") == "Ref 123456"


def test_a_default_title_from_a_file_name_is_scrubbed() -> None:
    assert _title_from("u12345678_A1.pdf") == "A1"
    assert _title_from("12345678.pdf") == "Untitled"
    assert _title_from("Week_3_slides.pdf") == "Week 3 slides"
