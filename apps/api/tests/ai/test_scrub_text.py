"""scrub_text: page text goes to AI whole, so a quoted student number or email never does.

A student number in UP's format (``u`` or ``U`` and exactly 8 digits) becomes ``[id]`` and an
email address becomes ``[email]``. Underscores, dots, brackets and spaces all separate a number
from its neighbours, so ``x_u12345678.pdf`` is caught. Bare digit runs and other letter-digit
runs (hex in slides) stay: course text is full of them (ADR 0034, ADR 0035).
"""

import re

from hypothesis import given
from hypothesis import strategies as st

from app.ai.sources import scrub_text

STUDENT_NUMBER = re.compile(r"(?<![A-Za-z0-9])[uU]\d{8}(?!\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")

pieces = st.sampled_from(
    [
        "u12345678",
        "U12345678",
        "u1234567",
        "f123456789",
        "c12345678",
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

# Course-like words with a u-number placed beside any separator a file name or a page uses.
words = st.sampled_from(
    ["COS330", "Question", "3.2", "(5)", "marks", "x", "ST1", "pdf", "a1b2c3d4e5", "2016", ""]
)
separators = st.sampled_from(["_", ".", "(", ")", "-", "/", " "])
u_numbers = st.builds(
    lambda letter, digits: letter + digits,
    st.sampled_from(["u", "U"]),
    st.text(alphabet="0123456789", min_size=8, max_size=8),
)
planted = st.builds(
    lambda before, sep1, number, sep2, after: f"{before}{sep1}{number}{sep2}{after}",
    st.lists(words, max_size=4).map(" ".join),
    separators,
    u_numbers,
    separators,
    st.lists(words, max_size=4).map(" ".join),
)


def has_tokens(text: str) -> bool:
    return STUDENT_NUMBER.search(text) is not None or EMAIL.search(text) is not None


@given(texts)
def test_no_student_number_or_email_is_left(text: str) -> None:
    scrubbed = scrub_text(text)
    assert STUDENT_NUMBER.search(scrubbed) is None
    assert EMAIL.search(scrubbed) is None


@given(planted)
def test_a_u_number_beside_any_separator_is_scrubbed(text: str) -> None:
    scrubbed = scrub_text(text)
    assert STUDENT_NUMBER.search(scrubbed) is None
    assert "[id]" in scrubbed


@given(texts.filter(lambda t: not has_tokens(t)))
def test_text_without_them_is_unchanged(text: str) -> None:
    assert scrub_text(text) == text


@given(st.one_of(texts, planted))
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


def test_up_numbers_beside_separators_are_scrubbed() -> None:
    assert scrub_text("x_u12345678.pdf") == "x_[id].pdf"
    assert scrub_text("u12345678_ST1") == "[id]_ST1"
    assert scrub_text("(u12345678)") == "([id])"
    assert scrub_text("U12345678.") == "[id]."


def test_other_letter_digit_runs_stay() -> None:
    # Not UP's format: hex, another prefix, a u-number inside a word, too few or too many digits.
    for text in ["f123456789", "c12345678", "au12345678", "u1234567", "u123456789"]:
        assert scrub_text(text) == text
