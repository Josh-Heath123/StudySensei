"""The transcribe_pages job: one vision call per qualifying page, each saved as it's done,
every page re-checked just before (and after) its call (ADR 0034)."""

import base64
import hashlib
import io
import uuid
from dataclasses import dataclass
from pathlib import Path

import pytest
from PIL import Image as PILImage
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.client import LLMClient
from app.core.config import Settings
from app.jobs import queue
from app.jobs.kinds import TRANSCRIBE_PAGES
from app.jobs.tasks import transcribe_pages
from app.models import Job, Material, PageTranscription, PastPaper
from app.services.past_papers.transcription import (
    PROMPT_VERSION,
    TRANSCRIPTION_SYSTEM,
    queue_transcription,
    transcription_status,
)
from app.storage.base import blob_key
from app.storage.local import LocalStorage
from tests.academics.conftest import Rows
from tests.fakes import FakeLLM, ok, unauthorized
from tests.past_papers.conftest import add_paper, reviewed
from tests.search.conftest import run_jobs

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "paper.pdf"
VISION = "flash"  # the test client's vision route (tests/ai/conftest.py)
LONG = "Question 1 explains the protocol in full. " * 8


@dataclass(frozen=True)
class Paper:
    """IDs only: the worker's rollbacks expire ORM objects."""

    id: uuid.UUID
    user_id: uuid.UUID
    module_id: uuid.UUID


def ids(material: Material) -> Paper:
    return Paper(material.id, material.user_id, material.module_id)


async def change_paper(session: AsyncSession, paper: Paper, **values: object) -> None:
    await session.execute(
        update(PastPaper).where(PastPaper.material_id == paper.id).values(**values)
    )
    await session.commit()


async def stored_paper(
    session: AsyncSession, rows: Rows, tmp_path: Path, *, scanned: frozenset[int]
) -> Paper:
    """paper.pdf (2 pages) in storage, with extracted pages ``scanned`` (up to 3 pages: a
    page past the file's end is never rendered in these tests)."""
    await fresh(session, rows)
    data = FIXTURE.read_bytes()
    sha256 = hashlib.sha256(data).hexdigest()
    copy = tmp_path / "paper.pdf"
    copy.write_bytes(data)  # put() moves its source
    LocalStorage(tmp_path / "storage").put(blob_key(rows.user.id, sha256), copy)
    count = max(2, *scanned)
    paper = await add_paper(
        session,
        rows.user,
        rows.module,
        "ST1 2017",
        texts=[LONG] * count,
        scanned=scanned,
        sha256=sha256,
    )
    await reviewed(session, paper)
    return ids(paper)


async def fresh(session: AsyncSession, rows: Rows) -> None:
    """Load the user and module again (the AI client's usage store expired them)."""
    await session.refresh(rows.user)
    await session.refresh(rows.module)


async def transcribe(session: AsyncSession, paper: Paper, tmp_path: Path) -> None:
    queue.enqueue(
        session,
        TRANSCRIBE_PAGES,
        {"material_id": str(paper.id), "module_id": str(paper.module_id)},
        user_id=paper.user_id,
    )
    await session.commit()
    await run_jobs(session, tmp_path)


async def saved(session: AsyncSession, paper: Paper) -> dict[int, PageTranscription]:
    rows = await session.scalars(
        select(PageTranscription)
        .where(PageTranscription.material_id == paper.id)
        .execution_options(populate_existing=True)
    )
    return {row.page_number: row for row in rows}


async def test_a_scanned_page_is_read_and_stored_redacted_and_scrubbed(
    session: AsyncSession, alice: Rows, client: LLMClient, fake_llm: FakeLLM, tmp_path: Path
) -> None:
    paper = await stored_paper(session, alice, tmp_path, scanned=frozenset({2}))
    email = alice.user.email  # loaded before the worker runs
    fake_llm.reply(VISION, ok("Examiner: Prof J Smith\nQuestion 2 (5)\nStudent u12345678"))

    await transcribe(session, paper, tmp_path)

    [request] = fake_llm.requests
    system, user = request.body["messages"]
    assert system["content"] == TRANSCRIPTION_SYSTEM
    [text, image] = user["content"]
    assert text == {"type": "text", "text": "Page 2."}
    assert image["image_url"]["url"].startswith("data:image/png;base64,")
    # Nothing about the student: not their email, not even the paper's title.
    assert email not in fake_llm.sent_text()
    assert "ST1 2017" not in fake_llm.sent_text()
    page = (await saved(session, paper))[2]
    assert page.text == "Examiner: [name]\nQuestion 2 (5)\nStudent [id]"
    assert (page.model, page.prompt_version) == (f"gemini/{VISION}", PROMPT_VERSION)


async def test_a_page_left_out_while_it_is_read_is_not_kept(
    session: AsyncSession, alice: Rows, client: LLMClient, fake_llm: FakeLLM, tmp_path: Path
) -> None:
    paper = await stored_paper(session, alice, tmp_path, scanned=frozenset({1, 2}))

    async def leave_out_page_1() -> None:
        await change_paper(session, paper, excluded_pages=[1])

    fake_llm.before_reply(VISION, leave_out_page_1)
    fake_llm.reply(VISION, ok("SOMEONE'S MARKED ANSWERS"), ok("Question 2 (5)"))

    await transcribe(session, paper, tmp_path)

    assert len(fake_llm.requests) == 2
    assert {n: p.text for n, p in (await saved(session, paper)).items()} == {2: "Question 2 (5)"}


async def test_a_page_left_out_before_its_turn_is_never_sent(
    session: AsyncSession, alice: Rows, client: LLMClient, fake_llm: FakeLLM, tmp_path: Path
) -> None:
    paper = await stored_paper(session, alice, tmp_path, scanned=frozenset({1, 2}))

    async def leave_out_page_2() -> None:
        await change_paper(session, paper, excluded_pages=[2])

    fake_llm.before_reply(VISION, leave_out_page_2)
    fake_llm.reply(VISION, ok("Question 1 (5)"))

    await transcribe(session, paper, tmp_path)

    assert len(fake_llm.requests) == 1
    assert list(await saved(session, paper)) == [1]


@pytest.mark.parametrize("change", ["ai_off", "own_script"])
async def test_the_job_stops_when_the_paper_no_longer_qualifies(
    session: AsyncSession,
    alice: Rows,
    client: LLMClient,
    fake_llm: FakeLLM,
    tmp_path: Path,
    change: str,
) -> None:
    paper = await stored_paper(session, alice, tmp_path, scanned=frozenset({1, 2}))

    async def switch_off() -> None:
        if change == "ai_off":
            await session.execute(
                update(Material).where(Material.id == paper.id).values(allow_ai=False)
            )
            await session.commit()
        else:
            await change_paper(session, paper, own_submission=True)

    fake_llm.before_reply(VISION, switch_off)
    fake_llm.reply(VISION, ok("Question 1 (5)"))

    await transcribe(session, paper, tmp_path)

    # Page 1's reply isn't kept and page 2 is never sent.
    assert len(fake_llm.requests) == 1
    assert await saved(session, paper) == {}
    job = await session.scalar(select(Job).where(Job.kind == TRANSCRIBE_PAGES))
    assert job is not None and job.status == "succeeded"


async def test_a_failed_run_keeps_its_pages_and_a_rerun_continues(
    session: AsyncSession, alice: Rows, client: LLMClient, fake_llm: FakeLLM, tmp_path: Path
) -> None:
    paper = await stored_paper(session, alice, tmp_path, scanned=frozenset({1, 2}))
    user_id = paper.user_id
    fake_llm.reply(VISION, ok("Question 1 (5)"), unauthorized())

    await queue_transcription(session, paper.id, user_id=user_id)
    await run_jobs(session, tmp_path)

    status = await transcription_status(session, paper.id, user_id=user_id)
    assert (status.status, status.pages_done, status.pages_needed) == ("failed", [1], [2])
    assert status.error is not None

    fake_llm.reply(VISION, ok("Question 2 (5)"))
    await queue_transcription(session, paper.id, user_id=user_id)
    await run_jobs(session, tmp_path)

    assert len(fake_llm.requests) == 3  # page 1 wasn't sent again
    status = await transcription_status(session, paper.id, user_id=user_id)
    assert (status.status, status.pages_done, status.pages_needed) == ("idle", [1, 2], [])
    assert status.blocked == "nothing_to_do"


async def test_a_run_reads_at_most_the_page_limit(
    session: AsyncSession,
    alice: Rows,
    client: LLMClient,
    fake_llm: FakeLLM,
    tmp_path: Path,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    limited = settings.model_copy(update={"transcribe_max_pages": 1})
    monkeypatch.setattr(transcribe_pages, "get_settings", lambda: limited)
    paper = await stored_paper(session, alice, tmp_path, scanned=frozenset({1, 2}))
    fake_llm.reply(VISION, ok("Question 1 (5)"))

    await transcribe(session, paper, tmp_path)

    assert len(fake_llm.requests) == 1
    assert list(await saved(session, paper)) == [1]


async def test_an_image_material_is_its_own_page(
    session: AsyncSession, alice: Rows, client: LLMClient, fake_llm: FakeLLM, tmp_path: Path
) -> None:
    await fresh(session, alice)
    image = tmp_path / "scan.png"
    PILImage.new("RGB", (3200, 400), "white").save(image)
    data = image.read_bytes()
    sha256 = hashlib.sha256(data).hexdigest()
    LocalStorage(tmp_path / "storage").put(blob_key(alice.user.id, sha256), image)
    paper = await add_paper(
        session,
        alice.user,
        alice.module,
        "Scan",
        texts=[""],
        scanned=frozenset({1}),
        content_type="image/png",
        sha256=sha256,
    )
    await reviewed(session, paper)
    fake_llm.reply(VISION, ok("Question 1 (5)"))

    scan = ids(paper)
    await transcribe(session, scan, tmp_path)

    [request] = fake_llm.requests
    url = request.body["messages"][1]["content"][1]["image_url"]["url"]
    sent = PILImage.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))
    assert sent.size == (1600, 200)  # scaled down to the render width
    assert list(await saved(session, scan)) == [1]
