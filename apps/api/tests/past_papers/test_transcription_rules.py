"""Which scanned pages may be sent for transcription (transcribable_pages, transcription_block)
and what task 3 reads (paper_pages_for_prompt), all decided in queries (ADR 0034)."""

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.sources import (
    AI_OFF,
    OWN_SUBMISSION,
    SourcePage,
    paper_pages_for_prompt,
    transcribable_pages,
    transcription_block,
)
from app.models import Material
from app.services.errors import Invalid, NotFound
from app.services.past_papers.transcription import needs_transcription
from tests.academics.conftest import Rows
from tests.past_papers.conftest import add_paper, add_transcription, reviewed, set_paper

LONG = "Question 1 explains the protocol in full. " * 8  # over 200 characters
SHORT = "COS330 Semester test 1"  # a title over a scanned image
TEXTS = [LONG, SHORT, "", LONG]


async def scanned_paper(session: AsyncSession, rows: Rows) -> Material:
    """Page 1 has text, page 2 a short title only, page 3 no text layer, page 4 text."""
    return await add_paper(
        session, rows.user, rows.module, "ST1 2017", texts=TEXTS, scanned=frozenset({3})
    )


def test_a_page_needs_transcription_when_scanned_or_nearly_empty() -> None:
    assert needs_transcription(True, 5000)
    assert needs_transcription(False, 199)
    assert needs_transcription(False, 0)
    assert not needs_transcription(False, 200)


async def test_scanned_and_nearly_empty_pages_are_transcribable(
    session: AsyncSession, alice: Rows
) -> None:
    paper = await scanned_paper(session, alice)
    await reviewed(session, paper)
    assert await transcribable_pages(session, paper.id, user_id=alice.user.id) == [2, 3]
    assert await transcription_block(session, paper.id, user_id=alice.user.id) is None


async def test_nothing_goes_until_year_and_sitting_are_set(
    session: AsyncSession, alice: Rows
) -> None:
    paper = await scanned_paper(session, alice)
    for values in ({}, {"year": 2017}, {"sitting": "test_1"}):
        await set_paper(session, paper, **({"year": None, "sitting": None} | values))
        assert await transcribable_pages(session, paper.id, user_id=alice.user.id) == []
        assert (
            await transcription_block(session, paper.id, user_id=alice.user.id) == "details_missing"
        )


async def test_a_paper_with_nothing_to_transcribe_is_never_blocked_for_its_details(
    session: AsyncSession, alice: Rows
) -> None:
    paper = await add_paper(session, alice.user, alice.module, texts=[LONG, LONG])
    assert await transcription_block(session, paper.id, user_id=alice.user.id) == "nothing_to_do"
    scanned = await scanned_paper(session, alice)
    await set_paper(session, scanned, excluded_pages=[2, 3])
    assert await transcription_block(session, scanned.id, user_id=alice.user.id) == "nothing_to_do"


async def test_left_out_pages_are_never_transcribable(session: AsyncSession, alice: Rows) -> None:
    paper = await scanned_paper(session, alice)
    await reviewed(session, paper, excluded_pages=[3])
    assert await transcribable_pages(session, paper.id, user_id=alice.user.id) == [2]


async def test_a_page_with_a_transcription_is_not_sent_again(
    session: AsyncSession, alice: Rows
) -> None:
    paper = await scanned_paper(session, alice)
    await reviewed(session, paper)
    await add_transcription(session, paper, 2, "Question 2 (5)")
    assert await transcribable_pages(session, paper.id, user_id=alice.user.id) == [3]

    await add_transcription(session, paper, 3, "Question 3 (5)")
    assert await transcribable_pages(session, paper.id, user_id=alice.user.id) == []
    assert await transcription_block(session, paper.id, user_id=alice.user.id) == "nothing_to_do"


async def test_ai_off_blocks_every_page(session: AsyncSession, alice: Rows) -> None:
    paper = await scanned_paper(session, alice)
    await reviewed(session, paper)
    await session.execute(update(Material).where(Material.id == paper.id).values(allow_ai=False))
    await session.commit()
    assert await transcribable_pages(session, paper.id, user_id=alice.user.id) == []
    assert await transcription_block(session, paper.id, user_id=alice.user.id) == "ai_off"


async def test_an_own_script_blocks_every_page_even_with_ai_on(
    session: AsyncSession, alice: Rows
) -> None:
    paper = await scanned_paper(session, alice)
    # Bypassing the service (which turns AI off): the own-script check holds on its own.
    await reviewed(session, paper, own_submission=True)
    assert await transcribable_pages(session, paper.id, user_id=alice.user.id) == []
    assert await transcription_block(session, paper.id, user_id=alice.user.id) == "own_script"


async def test_other_kinds_and_other_users_get_nothing(
    session: AsyncSession, alice: Rows, bob: Rows
) -> None:
    paper = await scanned_paper(session, alice)
    await reviewed(session, paper)
    assert await transcribable_pages(session, paper.id, user_id=bob.user.id) == []
    with pytest.raises(NotFound):
        await transcription_block(session, paper.id, user_id=bob.user.id)

    await session.execute(update(Material).where(Material.id == paper.id).values(kind="notes"))
    await session.commit()
    assert await transcribable_pages(session, paper.id, user_id=alice.user.id) == []
    with pytest.raises(NotFound):
        await transcription_block(session, paper.id, user_id=alice.user.id)


# --- paper_pages_for_prompt (task 3's way in) ------------------------------------------


async def test_a_transcription_stands_in_for_the_missing_text(
    session: AsyncSession, alice: Rows
) -> None:
    paper = await scanned_paper(session, alice)
    await reviewed(session, paper)
    await add_transcription(session, paper, 3, "Question 3 (5)")

    title, pages = await paper_pages_for_prompt(session, paper.id, user_id=alice.user.id)

    assert title == "ST1 2017"
    assert pages == [
        SourcePage(1, None, LONG),
        # Needs transcription, has none: empty, flagged as scanned.
        SourcePage(2, None, "", is_scanned=True),
        SourcePage(3, None, "Question 3 (5)"),
        SourcePage(4, None, LONG),
    ]


async def test_paper_pages_leave_out_excluded_pages_entirely(
    session: AsyncSession, alice: Rows
) -> None:
    paper = await scanned_paper(session, alice)
    await reviewed(session, paper, excluded_pages=[2, 3])
    await add_transcription(session, paper, 3, "SOMEONE'S MARKED ANSWERS")

    _, pages = await paper_pages_for_prompt(session, paper.id, user_id=alice.user.id)

    assert [p.page_number for p in pages] == [1, 4]
    assert all("ANSWERS" not in p.text for p in pages)


async def test_paper_pages_refuse_ai_off_and_own_scripts(
    session: AsyncSession, alice: Rows
) -> None:
    paper = await scanned_paper(session, alice)
    await session.execute(update(Material).where(Material.id == paper.id).values(allow_ai=False))
    await session.commit()
    with pytest.raises(Invalid, match=AI_OFF):
        await paper_pages_for_prompt(session, paper.id, user_id=alice.user.id)

    await session.execute(update(Material).where(Material.id == paper.id).values(allow_ai=True))
    await set_paper(session, paper, own_submission=True)
    with pytest.raises(Invalid, match=OWN_SUBMISSION):
        await paper_pages_for_prompt(session, paper.id, user_id=alice.user.id)


async def test_paper_pages_are_only_for_the_users_past_papers(
    session: AsyncSession, alice: Rows, bob: Rows
) -> None:
    paper = await scanned_paper(session, alice)
    with pytest.raises(NotFound):
        await paper_pages_for_prompt(session, paper.id, user_id=bob.user.id)
    await session.execute(update(Material).where(Material.id == paper.id).values(kind="notes"))
    await session.commit()
    with pytest.raises(NotFound):
        await paper_pages_for_prompt(session, paper.id, user_id=alice.user.id)


async def test_paper_pages_scrub_student_numbers_and_emails(
    session: AsyncSession, alice: Rows
) -> None:
    planted = "Submitted by u12345678 (a.student@example.com). " * 6
    paper = await add_paper(
        session,
        alice.user,
        alice.module,
        "u12345678 ST1",
        texts=[planted, SHORT],
        scanned=frozenset(),
    )
    await add_transcription(session, paper, 2, "Marked for u87654321 (5)")

    title, pages = await paper_pages_for_prompt(session, paper.id, user_id=alice.user.id)

    sent = title + "".join(p.text for p in pages)
    assert "12345678" not in sent and "87654321" not in sent and "@" not in sent
    assert "[id]" in pages[0].text and "[email]" in pages[0].text
    assert pages[1].text == "Marked for [id] (5)"


async def test_paper_pages_redact_names_on_text_layer_pages_too(
    session: AsyncSession, alice: Rows
) -> None:
    """Text-layer pages are never transcribed, so they're redacted on the way out (ADR 0037);
    a transcription stored under older rules gets today's rules the same way."""
    named = "Examiner: Prof A Smith\n" + LONG
    paper = await add_paper(
        session, alice.user, alice.module, "ST1 2017", texts=[named, SHORT], scanned=frozenset()
    )
    await add_transcription(session, paper, 2, "Set by Prof AB SMITH. Question 2 (5)")

    _, pages = await paper_pages_for_prompt(session, paper.id, user_id=alice.user.id)

    assert pages[0].text.startswith("Examiner: [name]\n")
    assert "Smith" not in pages[0].text
    assert pages[1].text == "Set by [name]. Question 2 (5)"
