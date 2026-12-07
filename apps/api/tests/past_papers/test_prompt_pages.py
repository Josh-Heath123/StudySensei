"""The paper pipeline's way to AI (material_pages_for_prompt) honours own scripts and left-out
pages, in the query (ADR 0033)."""

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.sources import OWN_SUBMISSION, material_pages_for_prompt
from app.models import Material, PastPaper
from app.services.errors import Invalid
from tests.academics.conftest import Rows
from tests.past_papers.conftest import add_paper

TEXTS = ["Page one questions", "SOMEONE'S MARKED ANSWERS", "Page three questions"]


async def test_left_out_pages_are_not_returned_at_all(session: AsyncSession, alice: Rows) -> None:
    paper = await add_paper(session, alice.user, alice.module, "ST1 2017", texts=TEXTS)
    await session.execute(
        update(PastPaper).where(PastPaper.material_id == paper.id).values(excluded_pages=[2])
    )
    await session.commit()

    title, pages = await material_pages_for_prompt(session, paper.id, user_id=alice.user.id)

    assert title == "ST1 2017"
    assert [(p.page_number, p.text) for p in pages] == [
        (1, "Page one questions"),
        (3, "Page three questions"),
    ]
    assert all("ANSWERS" not in p.text for p in pages)


async def test_a_paper_with_nothing_left_out_returns_every_page(
    session: AsyncSession, alice: Rows
) -> None:
    paper = await add_paper(session, alice.user, alice.module, texts=TEXTS)
    _, pages = await material_pages_for_prompt(session, paper.id, user_id=alice.user.id)
    assert [p.page_number for p in pages] == [1, 2, 3]


async def test_an_own_script_is_refused_even_with_ai_on(session: AsyncSession, alice: Rows) -> None:
    paper = await add_paper(session, alice.user, alice.module, texts=TEXTS)
    # Bypassing the service (which turns AI off): the own-script check holds on its own.
    await session.execute(
        update(PastPaper).where(PastPaper.material_id == paper.id).values(own_submission=True)
    )
    await session.execute(update(Material).where(Material.id == paper.id).values(allow_ai=True))
    await session.commit()

    with pytest.raises(Invalid, match=OWN_SUBMISSION):
        await material_pages_for_prompt(session, paper.id, user_id=alice.user.id)


async def test_other_kinds_are_unaffected(session: AsyncSession, alice: Rows) -> None:
    paper = await add_paper(session, alice.user, alice.module, texts=TEXTS)
    # A material without a past_papers row (any other kind) returns every page.
    await session.execute(PastPaper.__table__.delete().where(PastPaper.material_id == paper.id))
    await session.execute(update(Material).where(Material.id == paper.id).values(kind="notes"))
    await session.commit()
    _, pages = await material_pages_for_prompt(session, paper.id, user_id=alice.user.id)
    assert len(pages) == 3
