"""Finding a past paper's questions over HTTP (ADR 0037): the reasons it can't start, one
pending parse at a time, and the questions with their checks (never their anchors).
Every text here is invented."""

from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs.kinds import PARSE_PAPER
from app.models import Job, Material, PastPaper, PastQuestion, PastQuestionTopic
from app.services.past_papers.questions import (
    AI_OFF,
    ALREADY,
    CONFIRMED,
    DETAILS,
    OWN_SCRIPT,
    TRANSCRIBE,
)
from tests.academics.conftest import Rows
from tests.past_papers.conftest import add_paper, add_transcription, reviewed

LONG = "Question 1 asks about an invented firewall rule and its packets. " * 4


async def jobs(session: AsyncSession) -> int:
    count = await session.scalar(
        select(func.count()).select_from(Job).where(Job.kind == PARSE_PAPER)
    )
    return count or 0


async def refused(api: AsyncClient, paper: Material, words: str) -> None:
    response = await api.post(f"/materials/{paper.id}/parse")
    assert response.status_code == 422, response.text
    assert words in response.text
    view = (await api.get(f"/materials/{paper.id}/questions")).json()
    assert view["blocked"] == words


async def test_each_reason_it_cannot_start_is_said_in_plain_words(
    alice_api: AsyncClient, alice: Rows, session: AsyncSession
) -> None:
    paper = await add_paper(
        session, alice.user, alice.module, texts=[LONG, ""], scanned=frozenset({2})
    )
    await refused(alice_api, paper, DETAILS)

    await reviewed(session, paper)
    await refused(alice_api, paper, TRANSCRIBE)

    await add_transcription(session, paper, 2, "Question 2 (5)")
    await session.execute(update(Material).where(Material.id == paper.id).values(allow_ai=False))
    await session.commit()
    await refused(alice_api, paper, AI_OFF)

    await session.execute(
        update(PastPaper).where(PastPaper.material_id == paper.id).values(own_submission=True)
    )
    await session.commit()
    await refused(alice_api, paper, OWN_SCRIPT)

    await session.execute(
        update(PastPaper).where(PastPaper.material_id == paper.id).values(own_submission=False)
    )
    await session.execute(update(Material).where(Material.id == paper.id).values(allow_ai=True))
    session.add(
        PastQuestion(
            user_id=alice.user.id, module_id=alice.module.id, material_id=paper.id,
            number="1", marks=5, page=1, position=0, source="ai", status="confirmed",
        )
    )  # fmt: skip
    await session.commit()
    await refused(alice_api, paper, CONFIRMED)
    assert await jobs(session) == 0


async def test_starting_queues_one_job_and_a_second_start_is_a_conflict(
    alice_api: AsyncClient, alice: Rows, session: AsyncSession
) -> None:
    paper = await add_paper(session, alice.user, alice.module, texts=[LONG])
    await reviewed(session, paper)
    url = f"/materials/{paper.id}/parse"

    started = await alice_api.post(url)
    assert started.status_code == 200, started.text
    assert (started.json()["job"], started.json()["blocked"]) == ("queued", None)
    again = await alice_api.post(url)
    assert again.status_code == 409
    assert ALREADY in again.text
    assert await jobs(session) == 1


async def test_questions_come_in_order_with_topics_and_checks_and_no_anchors(
    alice_api: AsyncClient, alice: Rows, session: AsyncSession
) -> None:
    paper = await add_paper(session, alice.user, alice.module, texts=[LONG, LONG])
    await reviewed(session, paper, printed_total=Decimal(10))
    await session.execute(
        update(PastPaper)
        .where(PastPaper.material_id == paper.id)
        .values(parse_status="needs_review", parse_model="a/seg; b/cls", ai_total=Decimal(9))
    )
    parent = PastQuestion(
        user_id=alice.user.id, module_id=alice.module.id, material_id=paper.id,
        number="1", marks=None, page=1, position=0, source="ai",
    )  # fmt: skip
    session.add(parent)
    await session.flush()
    first = PastQuestion(
        user_id=alice.user.id, module_id=alice.module.id, material_id=paper.id,
        parent_id=parent.id, number="1.a", marks=Decimal(4), page=1, position=1, source="ai",
        anchor="Question 1 asks about an invented", type="recall",
    )  # fmt: skip
    second = PastQuestion(
        user_id=alice.user.id, module_id=alice.module.id, material_id=paper.id,
        parent_id=parent.id, number="1.c", marks=Decimal(3), page=1, position=2, source="ai",
        anchor="Words that are not on the page", type="apply",
    )  # fmt: skip
    session.add_all([first, second])
    await session.flush()
    session.add(
        PastQuestionTopic(
            question_id=first.id, topic_id=alice.topic.id,
            user_id=alice.user.id, module_id=alice.module.id, rank=1,
        )
    )  # fmt: skip
    await session.commit()

    response = await alice_api.get(f"/materials/{paper.id}/questions")

    assert response.status_code == 200
    body = response.json()
    assert all("anchor" not in q for q in body["questions"])
    assert "invented" not in response.text and "not on the page" not in response.text
    assert (body["parse_status"], body["parse_model"], body["job"]) == (
        "needs_review",
        "a/seg; b/cls",
        "idle",
    )
    assert (body["printed_total"], body["ai_total"], body["marks_sum"]) == (10, 9, 7)
    assert [(q["number"], q["marks"], q["type"]) for q in body["questions"]] == [
        ("1", None, None),
        ("1.a", 4, "recall"),
        ("1.c", 3, "apply"),
    ]
    assert body["questions"][1]["topics"] == [
        {"topic_id": str(alice.topic.id), "name": alice.topic.name, "rank": 1}
    ]
    assert body["questions"][1]["parent_id"] == body["questions"][0]["id"]
    checks = {c["kind"]: c for c in body["checks"]}
    assert checks["marks_total"] == {
        "kind": "marks_total",
        "level": "problem",
        "numbers": [],
        "pages": [],
        "leaf_total": 7,
        "expected": 10,
        "source": "printed",
    }
    assert checks["number_gap"]["numbers"] == ["1.b"]
    assert checks["anchor_not_found"]["numbers"] == ["1.c"]
    assert checks["no_topic"]["numbers"] == ["1.c"]
    assert checks["page_without_parts"] == {
        "kind": "page_without_parts",
        "level": "warning",
        "numbers": [],
        "pages": [2],
        "leaf_total": None,
        "expected": None,
        "source": None,
    }


async def test_only_a_past_paper_has_questions(
    alice_api: AsyncClient, alice: Rows, session: AsyncSession
) -> None:
    paper = await add_paper(session, alice.user, alice.module, texts=[LONG])
    await session.execute(update(Material).where(Material.id == paper.id).values(kind="slides"))
    await session.execute(PastPaper.__table__.delete().where(PastPaper.material_id == paper.id))
    await session.commit()
    assert (await alice_api.get(f"/materials/{paper.id}/questions")).status_code == 404
    assert (await alice_api.post(f"/materials/{paper.id}/parse")).status_code == 404
