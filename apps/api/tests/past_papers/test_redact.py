"""redact_text: staff names printed on a paper never reach storage or a prompt (ADR 0034).

All names here are invented.
"""

from app.ai.redaction import REDACTED, redact_text


def test_titled_names_and_examiner_lines_are_redacted() -> None:
    text = (
        "Examiners: Prof A. B. Someone\nInternal Examiner: Dr Jane Doe\n"
        "Suppose Prof Smith wants to share code. Ms Ndlovu agrees.\nNo names here."
    )
    out = redact_text(text)
    for name in ("Someone", "Jane", "Doe", "Smith", "Ndlovu"):
        assert name not in out
    assert "Suppose [name] wants to share code." in out
    assert out.endswith("No names here.")


def test_each_label_keeps_itself_and_loses_the_rest_of_its_line() -> None:
    labels = [
        "Examiner",
        "Examiners",
        "Internal examiner",
        "External Examiner",
        "Moderator",
        "Lecturer",
        "Lecturers",
        "Invigilator",
        "INTERNAL EXAMINER",
    ]
    for label in labels:
        out = redact_text(f"Semester test 1\n{label}: Thandi Mokoena, Sipho Dlamini\nTime: 60 min")
        assert out == f"Semester test 1\n{label}: {REDACTED}\nTime: 60 min", label


def test_a_label_in_a_table_cell_is_caught_without_a_colon() -> None:
    assert redact_text("Lecturer\tThandi Mokoena") == f"Lecturer\t{REDACTED}"
    assert redact_text("Moderator    Sipho Dlamini") == f"Moderator    {REDACTED}"


def test_an_empty_label_redacts_the_next_line_when_it_is_only_a_name() -> None:
    for name in ("Thandi Mokoena", "Prof T. Mokoena", "DR S DLAMINI", "T. Mokoena and S. Dlamini"):
        out = redact_text(f"Examiner:\n{name}\nMarks: 50")
        assert out == f"Examiner:\n{REDACTED}\nMarks: 50", name


def test_an_empty_label_leaves_a_next_line_that_is_not_a_name() -> None:
    text = "Examiner:\nAnswer all questions in the spaces provided.\nQuestion 1 (5)"
    assert redact_text(text) == text


def test_titled_names_in_capitals_are_caught() -> None:
    assert redact_text("Set by PROF J SMITH for 2016") == f"Set by {REDACTED} for 2016"
    assert redact_text("PROF SMITH") == REDACTED
    assert redact_text("DR J. DOE (internal)") == f"{REDACTED} (internal)"


def test_course_words_after_a_capital_abbreviation_stay() -> None:
    # Disaster recovery, a word processor: no initial, so not a name.
    text = "Describe a DR SITE. Write it in MS WORD."
    assert redact_text(text) == text


def test_ordinary_sentences_about_lecturers_stay() -> None:
    text = "Explain why a lecturer should hash passwords (4)"
    assert redact_text(text) == text


def test_a_mixed_case_title_before_initials_and_a_surname_in_capitals_is_caught() -> None:
    for name in ("Prof AB SMITH", "Dr C. JONES", "Prof A. B. MOKOENA", "Mrs T DLAMINI"):
        out = redact_text(f"Set by {name} in 2016.")
        assert out == f"Set by {REDACTED} in 2016.", name


def test_numbered_lines_after_a_labelled_line_are_redacted_while_they_hold_only_names() -> None:
    for marker in ("2.", "2)", "-"):
        text = (
            "Examiner: 1. Prof A Smith\n"
            f"{marker} Thandi Mokoena\n"
            f"{marker} Sipho Dlamini\n"
            "Time: 90 minutes\n"
            f"{marker} Jane Doe"
        )
        out = redact_text(text).split("\n")
        assert out[0] == f"Examiner: {REDACTED}", marker
        assert out[1] == f"{marker} {REDACTED}", marker
        assert out[2] == f"{marker} {REDACTED}", marker
        # The first line that isn't a marker and a name ends the list.
        assert out[3] == "Time: 90 minutes"
        assert out[4] == f"{marker} Jane Doe", marker


def test_a_numbered_list_under_an_empty_label_is_redacted() -> None:
    out = redact_text("Examiners:\n1. Thandi Mokoena\n2. Sipho Dlamini\nInstructions")
    assert out == f"Examiners:\n1. {REDACTED}\n2. {REDACTED}\nInstructions"


def test_numbered_questions_after_a_labelled_line_stay() -> None:
    text = "Examiner: Prof A Smith\n1. Explain how a firewall filters packets. (5)\n2. List two"
    out = redact_text(text).split("\n")
    assert out[1:] == ["1. Explain how a firewall filters packets. (5)", "2. List two"]


def test_capital_abbreviations_still_stay_after_the_new_rules() -> None:
    assert redact_text("Plan a DR SITE in MS WORD.") == "Plan a DR SITE in MS WORD."
    assert redact_text("Dr SITE") == "Dr SITE"  # no initial: not a name
