"""Postgres keeps past papers, questions and their topics on one user, module and paper."""

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Material,
    MaterialPage,
    PageTranscription,
    PastPaper,
    PastQuestion,
    PastQuestionTopic,
    Topic,
)
from tests.academics.conftest import Rows, make_rows
from tests.past_papers.conftest import add_paper, question


async def assert_rejected(session: AsyncSession, row: object) -> None:
    with pytest.raises(IntegrityError):
        async with session.begin_nested():
            session.add(row)
            await session.flush()


async def added(session: AsyncSession, row: PastQuestion) -> PastQuestion:
    session.add(row)
    await session.flush()
    return row


async def test_a_question_and_its_parent_are_on_the_same_paper(
    session: AsyncSession, alice: Rows
) -> None:
    one = await add_paper(session, alice.user, alice.module, "One")
    two = await add_paper(session, alice.user, alice.module, "Two")
    parent = await added(session, question(one, "1"))

    await assert_rejected(session, question(two, "1.a", parent_id=parent.id))
    child = await added(session, question(one, "1.a", parent_id=parent.id, position=1))
    assert child.parent_id == parent.id


async def test_a_question_is_not_its_own_parent(session: AsyncSession, alice: Rows) -> None:
    paper = await add_paper(session, alice.user, alice.module)
    row = await added(session, question(paper))
    with pytest.raises(IntegrityError):
        async with session.begin_nested():
            row.parent_id = row.id
            await session.flush()


async def test_a_number_is_unique_on_its_paper(session: AsyncSession, alice: Rows) -> None:
    paper = await add_paper(session, alice.user, alice.module)
    await added(session, question(paper, "2.a"))
    await assert_rejected(session, question(paper, "2.a", position=1))


async def test_a_topic_from_another_module_is_rejected(session: AsyncSession, alice: Rows) -> None:
    other = await make_rows(session, alice.user, code="COS301")
    paper = await add_paper(session, alice.user, alice.module)
    row = await added(session, question(paper))

    for module_id in (alice.module.id, other.module.id):
        await assert_rejected(
            session,
            PastQuestionTopic(
                question_id=row.id,
                topic_id=other.topic.id,
                user_id=alice.user.id,
                module_id=module_id,
                rank=1,
            ),
        )
    session.add(
        PastQuestionTopic(
            question_id=row.id,
            topic_id=alice.topic.id,
            user_id=alice.user.id,
            module_id=alice.module.id,
            rank=1,
        )
    )
    await session.flush()


async def test_rows_mixing_users_are_rejected(
    session: AsyncSession, alice: Rows, bob: Rows
) -> None:
    paper = await add_paper(session, alice.user, alice.module)
    bobs = await add_paper(session, bob.user, bob.module)
    # A paper row for alice's material owned by bob, or in bob's module.
    await assert_rejected(
        session, PastPaper(material_id=paper.id, user_id=bob.user.id, module_id=alice.module.id)
    )
    # A question on alice's paper owned by bob.
    await assert_rejected(session, question(paper, user_id=bob.user.id))
    # A question on bob's paper in alice's module.
    await assert_rejected(session, question(bobs, module_id=alice.module.id))
    # bob's topic link on alice's question.
    row = await added(session, question(paper))
    await assert_rejected(
        session,
        PastQuestionTopic(
            question_id=row.id,
            topic_id=alice.topic.id,
            user_id=bob.user.id,
            module_id=alice.module.id,
            rank=1,
        ),
    )


async def test_paper_checks(session: AsyncSession, alice: Rows) -> None:
    paper = await add_paper(session, alice.user, alice.module)
    row = await session.get(PastPaper, paper.id)
    assert row is not None
    assert (row.excluded_pages, row.own_submission, row.parse_status) == ([], False, "not_parsed")
    for field, value in [
        ("year", 1989),
        ("year", 2101),
        ("sitting", "midterm"),
        ("printed_total", 0),
        ("excluded_pages", [0, 2]),
        ("parse_status", "done"),
    ]:
        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                setattr(row, field, value)
                await session.flush()
        await session.refresh(row)
    # An own script is never parsed.
    with pytest.raises(IntegrityError):
        async with session.begin_nested():
            row.own_submission = True
            row.parse_status = "parsing"
            await session.flush()


async def test_deleting_the_material_deletes_its_paper_and_questions(
    session: AsyncSession, alice: Rows
) -> None:
    paper = await add_paper(session, alice.user, alice.module)
    parent = await added(session, question(paper, "1"))
    await added(session, question(paper, "1.a", parent_id=parent.id, position=1))
    paper_id = paper.id
    await session.delete(await session.get(Material, paper_id))
    await session.flush()

    assert await session.get(PastPaper, paper_id) is None
    left = await session.scalars(select(PastQuestion).where(PastQuestion.material_id == paper_id))
    assert list(left) == []


async def test_deleting_a_topic_drops_its_links(session: AsyncSession, alice: Rows) -> None:
    paper = await add_paper(session, alice.user, alice.module)
    row = await added(session, question(paper))
    session.add(
        PastQuestionTopic(
            question_id=row.id,
            topic_id=alice.topic.id,
            user_id=alice.user.id,
            module_id=alice.module.id,
            rank=1,
        )
    )
    await session.flush()
    await session.delete(await session.get(Topic, alice.topic.id))
    await session.flush()
    links = await session.scalars(
        select(PastQuestionTopic).where(PastQuestionTopic.question_id == row.id)
    )
    assert list(links) == []


def transcription(paper: Material, **values: object) -> PageTranscription:
    fields: dict[str, object] = {
        "material_id": paper.id,
        "page_number": 1,
        "user_id": paper.user_id,
        "module_id": paper.module_id,
        "text": "Question 1 (5)",
    }
    return PageTranscription(**(fields | values))


async def test_a_transcription_stays_on_its_papers_user_and_module(
    session: AsyncSession, alice: Rows, bob: Rows
) -> None:
    other = await make_rows(session, alice.user, code="COS301")
    paper = await add_paper(session, alice.user, alice.module)

    await assert_rejected(session, transcription(paper, user_id=bob.user.id))
    await assert_rejected(session, transcription(paper, module_id=other.module.id))
    await assert_rejected(session, transcription(paper, page_number=0))
    session.add(transcription(paper))
    await session.flush()
    await assert_rejected(session, transcription(paper))  # one per page


async def test_re_extraction_keeps_transcriptions_and_deleting_the_paper_drops_them(
    session: AsyncSession, alice: Rows
) -> None:
    paper = await add_paper(session, alice.user, alice.module)
    session.add(transcription(paper))
    await session.commit()

    # Re-extraction replaces the pages: no FK, so the paid-for text stays.
    await session.execute(delete(MaterialPage).where(MaterialPage.material_id == paper.id))
    await session.commit()
    assert await session.scalar(select(func.count()).select_from(PageTranscription)) == 1

    await session.execute(delete(Material).where(Material.id == paper.id))
    await session.commit()
    assert await session.scalar(select(func.count()).select_from(PageTranscription)) == 0
