"""The parse_paper job: segmentation A (B page by page when A fails), classification C1, and
the draft questions saved in one transaction; the paper re-checked before each call
(ADR 0037). Every text here is invented."""

import json
import uuid
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.client import LLMClient
from app.ai.sources import AI_OFF, UNTRUSTED
from app.jobs import queue
from app.jobs.kinds import PARSE_PAPER
from app.jobs.tasks.parse_paper import (
    PURPOSE_CLASSIFY,
    PURPOSE_SEGMENT,
    PURPOSE_SEGMENT_PAGE,
)
from app.models import AIUsage, Job, Material, PastPaper, PastQuestion, PastQuestionTopic, Topic
from tests.academics.conftest import Rows
from tests.fakes import FakeLLM, ok, rate_limited
from tests.past_papers.conftest import add_paper, reviewed
from tests.search.conftest import run_jobs

LONG = "Question 1 asks about an invented firewall rule and its packets. " * 4
PAGE_2 = "Examiner: Prof A Smith\nQuestion 2 a) Explain the rule. (3) b) Apply it. (4) " * 3
LONG_ROUTE = "flash-lite"  # the test client's long role: Flash-Lite, then Groq
SMART_ROUTE = "flash"  # the smart role: Flash, then Groq


@dataclass(frozen=True)
class Paper:
    """IDs only: the worker's rollbacks expire ORM objects."""

    id: uuid.UUID
    user_id: uuid.UUID
    module_id: uuid.UUID
    topic: uuid.UUID  # the module's chapter (t1)
    subtopic: uuid.UUID  # its subtopic (t2)
    email: str


async def text_paper(session: AsyncSession, rows: Rows) -> Paper:
    """Two text-layer pages, details reviewed; the module's topics are the chapter from
    ``make_rows`` (t1) and one subtopic under it (t2)."""
    subtopic = Topic(
        user_id=rows.user.id,
        module_id=rows.module.id,
        parent_id=rows.topic.id,
        name="Packet filtering",
        position=0,
    )
    session.add(subtopic)
    await session.commit()
    paper = await add_paper(
        session, rows.user, rows.module, "ST1 2017", texts=[LONG, PAGE_2], scanned=frozenset()
    )
    await reviewed(session, paper)
    return Paper(
        paper.id, rows.user.id, rows.module.id, rows.topic.id, subtopic.id, rows.user.email
    )


def segmented(total: float | None = 12) -> httpx.Response:
    return ok(
        json.dumps(
            {
                "total_marks": total,
                "questions": [
                    {"number": "1", "parent": None, "marks": 5, "page": 1,
                     "first_words": "asks about an invented firewall rule"},
                    {"number": "a", "parent": "2", "marks": 3, "page": 2,
                     "first_words": "Explain the rule"},
                    {"number": "b", "parent": "2", "marks": 4, "page": 2,
                     "first_words": "Apply it"},
                ],
            }
        )
    )  # fmt: skip


def classified(*answers: dict[str, Any]) -> httpx.Response:
    return ok(json.dumps({"questions": list(answers)}))


async def parse(session: AsyncSession, paper: Paper, tmp_path: Path) -> None:
    queue.enqueue(
        session,
        PARSE_PAPER,
        {"material_id": str(paper.id), "module_id": str(paper.module_id)},
        user_id=paper.user_id,
    )
    await session.commit()
    await run_jobs(session, tmp_path)


async def questions(session: AsyncSession, paper: Paper) -> list[PastQuestion]:
    return list(
        await session.scalars(
            select(PastQuestion)
            .where(PastQuestion.material_id == paper.id)
            .order_by(PastQuestion.position)
            .execution_options(populate_existing=True)
        )
    )


async def paper_row(session: AsyncSession, paper: Paper) -> PastPaper:
    row = await session.scalar(
        select(PastPaper)
        .where(PastPaper.material_id == paper.id)
        .execution_options(populate_existing=True)
    )
    assert row is not None
    return row


async def purposes(session: AsyncSession, paper: Paper) -> list[tuple[str, str]]:
    rows = await session.execute(
        select(AIUsage.purpose, AIUsage.outcome).where(AIUsage.user_id == paper.user_id)
    )
    return sorted((p, o) for p, o in rows)


async def test_a_paper_is_segmented_classified_and_saved_as_drafts(
    session: AsyncSession, alice: Rows, client: LLMClient, fake_llm: FakeLLM, tmp_path: Path
) -> None:
    paper = await text_paper(session, alice)
    fake_llm.reply(
        LONG_ROUTE,
        segmented(),
        classified(
            {"number": "1", "topics": ["t2", "t9", "t1"], "type": "recall"},
            {"number": "2.a", "topics": ["t1"], "type": "explain"},
        ),
    )

    await parse(session, paper, tmp_path)

    found = await questions(session, paper)
    by_number = {q.number: q for q in found}
    assert [(q.number, q.marks, q.page, q.type) for q in found] == [
        ("1", 5, 1, "recall"),
        ("2", None, 2, None),  # inferred: nobody listed it
        ("2.a", 3, 2, "explain"),
        ("2.b", 4, 2, None),  # C1 didn't answer it
    ]
    assert by_number["2.a"].parent_id == by_number["2"].id
    assert all((q.source, q.status) == ("ai", "draft") for q in found)
    ranks = await session.execute(
        select(PastQuestionTopic.topic_id, PastQuestionTopic.rank)
        .where(PastQuestionTopic.question_id == by_number["1"].id)
        .order_by(PastQuestionTopic.rank)
    )
    # Known codes in order, the unknown t9 dropped.
    assert list(ranks) == [(paper.subtopic, 1), (paper.topic, 2)]
    row = await paper_row(session, paper)
    assert row.parse_status == "needs_review"
    assert row.parse_model == f"gemini/{LONG_ROUTE}; gemini/{LONG_ROUTE}"
    assert (row.ai_total, row.printed_total, row.parse_error) == (Decimal(12), None, None)
    job = await session.scalar(select(Job).where(Job.kind == PARSE_PAPER))
    assert job is not None
    assert (job.payload["repeats"], job.payload["unknown_codes"]) == ([], 1)

    segment_request, classify_request = fake_llm.requests
    for request in (segment_request, classify_request):
        messages = request.body["messages"]
        assert any(UNTRUSTED in m["content"] for m in messages if m["role"] == "system")
        user = messages[-1]["content"]
        assert "<material>" in user and "</material>" in user
    classify_user = classify_request.body["messages"][-1]["content"]
    assert "Parts to classify: 1, 2.a, 2.b" in classify_user
    assert "t2: Packet filtering" in classify_user
    sent = fake_llm.sent_text()
    assert "Smith" not in sent and "[name]" in sent  # redacted on the way out
    assert "ST1 2017" not in sent and paper.email not in sent


async def test_b_runs_page_by_page_when_a_fails_twice(
    session: AsyncSession, alice: Rows, client: LLMClient, fake_llm: FakeLLM, tmp_path: Path
) -> None:
    paper = await text_paper(session, alice)
    page_1 = {"number": "1", "parent": None, "marks": 5, "page": 1, "first_words": "asks about"}
    page_2 = {"number": "2", "parent": None, "marks": 7, "page": 2, "first_words": "Explain"}
    fake_llm.reply(
        LONG_ROUTE,
        ok("not json"),
        ok("still not json"),
        classified({"number": "1", "topics": ["t1"], "type": "recall"}),
    )
    fake_llm.reply(
        SMART_ROUTE,
        ok(json.dumps({"questions": [page_1], "last_number": "1", "open_parent": None})),
        ok(json.dumps({"total_marks": 12, "questions": [page_2], "last_number": "2"})),
    )

    await parse(session, paper, tmp_path)

    assert [(q.number, q.marks) for q in await questions(session, paper)] == [
        ("1", Decimal(5)),
        ("2", Decimal(7)),
    ]
    assert await purposes(session, paper) == [
        (PURPOSE_CLASSIFY, "ok"),
        (PURPOSE_SEGMENT, "invalid_json"),
        (PURPOSE_SEGMENT, "invalid_json"),
        (PURPOSE_SEGMENT_PAGE, "ok"),
        (PURPOSE_SEGMENT_PAGE, "ok"),
    ]
    page_2_request = fake_llm.requests[3].body["messages"][-1]["content"]
    assert page_2_request.startswith("The previous page ended at part '1'")
    row = await paper_row(session, paper)
    assert row.parse_model == f"gemini/{SMART_ROUTE}; gemini/{LONG_ROUTE}"
    assert row.ai_total == 12


async def test_a_re_parse_replaces_ai_drafts_and_keeps_the_students_own(
    session: AsyncSession, alice: Rows, client: LLMClient, fake_llm: FakeLLM, tmp_path: Path
) -> None:
    paper = await text_paper(session, alice)
    for number, source in (("7", "ai"), ("9", "student")):
        session.add(
            PastQuestion(
                user_id=paper.user_id, module_id=paper.module_id, material_id=paper.id,
                number=number, marks=1, page=1, position=50, source=source,
            )
        )  # fmt: skip
    await session.commit()
    fake_llm.reply(LONG_ROUTE, segmented(), classified())

    await parse(session, paper, tmp_path)

    numbers = [q.number for q in await questions(session, paper)]
    assert "7" not in numbers and "9" in numbers
    assert numbers[:4] == ["1", "2", "2.a", "2.b"]


async def test_ai_turned_off_during_a_call_saves_nothing(
    session: AsyncSession, alice: Rows, client: LLMClient, fake_llm: FakeLLM, tmp_path: Path
) -> None:
    paper = await text_paper(session, alice)

    async def turn_ai_off() -> None:
        await session.execute(
            update(Material).where(Material.id == paper.id).values(allow_ai=False)
        )
        await session.commit()

    fake_llm.before_reply(LONG_ROUTE, turn_ai_off)
    fake_llm.reply(LONG_ROUTE, segmented(), classified())

    await parse(session, paper, tmp_path)

    assert await questions(session, paper) == []
    assert len(fake_llm.requests) == 1  # no classification after it
    row = await paper_row(session, paper)
    assert (row.parse_status, row.parse_error) == ("failed", AI_OFF)


async def test_an_own_script_ticked_during_a_call_stays_not_parsed(
    session: AsyncSession, alice: Rows, client: LLMClient, fake_llm: FakeLLM, tmp_path: Path
) -> None:
    paper = await text_paper(session, alice)

    async def own_script() -> None:
        await session.execute(
            update(Material).where(Material.id == paper.id).values(allow_ai=False)
        )
        await session.execute(
            update(PastPaper)
            .where(PastPaper.material_id == paper.id)
            .values(own_submission=True, parse_status="not_parsed")
        )
        await session.commit()

    fake_llm.before_reply(LONG_ROUTE, own_script)
    fake_llm.reply(LONG_ROUTE, segmented(), classified())

    await parse(session, paper, tmp_path)

    assert await questions(session, paper) == []
    assert (await paper_row(session, paper)).parse_status == "not_parsed"


async def test_busy_providers_wait_and_nothing_is_saved_yet(
    session: AsyncSession, alice: Rows, client: LLMClient, fake_llm: FakeLLM, tmp_path: Path
) -> None:
    paper = await text_paper(session, alice)
    fake_llm.reply(LONG_ROUTE, rate_limited(7200))
    fake_llm.reply("oss-120b", rate_limited(7200))

    await parse(session, paper, tmp_path)

    job = await session.scalar(select(Job).where(Job.kind == PARSE_PAPER))
    assert job is not None and job.status == "queued"  # rescheduled for later
    assert await questions(session, paper) == []
    assert (await paper_row(session, paper)).parse_status == "parsing"


async def test_a_paper_that_can_no_longer_be_parsed_is_not_sent(
    session: AsyncSession, alice: Rows, client: LLMClient, fake_llm: FakeLLM, tmp_path: Path
) -> None:
    paper = await text_paper(session, alice)
    await session.execute(
        update(PastPaper).where(PastPaper.material_id == paper.id).values(year=None)
    )
    await session.commit()

    await parse(session, paper, tmp_path)

    assert fake_llm.requests == []
    row = await paper_row(session, paper)
    assert row.parse_status == "failed"
    assert row.parse_error == "Add the year and sitting first."
