"""scrub_text: page text goes to AI whole, so a quoted student number or email never does.

A letter followed by 7 or more digits (``u12345678``) becomes ``[id]`` and an email address
becomes ``[email]``. Bare digit runs stay: course text is full of numbers (ADR 0034).
"""

import re

from hypothesis import given
from hypothesis import strategies as st

from app.ai.sources import scrub_text

STUDENT_NUMBER = re.compile(r"\b[A-Za-z]\d{7,}\b")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")

pieces = st.sampled_from(
    [
        "u12345678",
        "U1234567",
        "12345678",
        "a@b.co",
        "first.last+tag@mail.example.ac.za",
        "x@",
        "@y.z",
        "@",
        ".",
        "COS330",
        "Question 3.2 (5)",
        " ",
        "\n",
        "_",
        "-",
    ]
)
texts = st.one_of(
    st.text(max_size=80),
    st.lists(st.one_of(pieces, st.text(max_size=6)), max_size=10).map("".join),
    st.lists(st.one_of(pieces, st.text(max_size=6)), max_size=10).map(" ".join),
)


def has_tokens(text: str) -> bool:
    return STUDENT_NUMBER.search(text) is not None or EMAIL.search(text) is not None


@given(texts)
def test_no_student_number_or_email_is_left(text: str) -> None:
    scrubbed = scrub_text(text)
    assert STUDENT_NUMBER.search(scrubbed) is None
    assert EMAIL.search(scrubbed) is None


@given(texts.filter(lambda t: not has_tokens(t)))
def test_text_without_them_is_unchanged(text: str) -> None:
    assert scrub_text(text) == text


@given(texts)
def test_idempotent(text: str) -> None:
    once = scrub_text(text)
    assert scrub_text(once) == once


def test_examples() -> None:
    assert scrub_text("Marked by u12345678 on Friday") == "Marked by [id] on Friday"
    assert scrub_text("Mail first.last@up.ac.za today.") == "Mail [email] today."
    # Bare numbers are course content.
    assert (
        scrub_text("A 2048-bit key; 12345678 rounds (5)") == "A 2048-bit key; 12345678 rounds (5)"
    )
    assert scrub_text("") == ""
