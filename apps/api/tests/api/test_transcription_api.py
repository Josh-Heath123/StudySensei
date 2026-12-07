"""Transcription of a past paper's scanned pages over HTTP (ADR 0034)."""

from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs.kinds import TRANSCRIBE_PAGES
from app.models import Job, Material
from app.services.past_papers.transcription import ALREADY, BLOCKED
from tests.academics.conftest import Rows
from tests.past_papers.conftest import add_paper, add_transcription, reviewed

LONG = "Question 1 explains the protocol in full. " * 8


async def scanned(session: AsyncSession, rows: Rows) -> Material:
    return await add_paper(
        session, rows.user, rows.module, "ST1", texts=[LONG, "", ""], scanned=frozenset({2, 3})
    )


async def jobs(session: AsyncSession) -> int:
    count = await session.scalar(
        select(func.count()).select_from(Job).where(Job.kind == TRANSCRIBE_PAGES)
    )
    return count or 0


async def test_details_first_then_the_pages_are_offered(
    alice_api: AsyncClient, alice: Rows, session: AsyncSession
) -> None:
    paper = await scanned(session, alice)
    url = f"/materials/{paper.id}/transcription"

    before = (await alice_api.get(url)).json()
    assert before == {
        "pages_needed": [],
        "pages_done": [],
        "blocked": "details_missing",
        "status": "idle",
        "error": None,
    }
    refused = await alice_api.post(url)
    assert refused.status_code == 422
    assert BLOCKED["details_missing"] in refused.text
    assert await jobs(session) == 0

    await reviewed(session, paper, excluded_pages=[3])
    after = (await alice_api.get(url)).json()
    assert (after["pages_needed"], after["blocked"]) == ([2], None)


async def test_starting_queues_one_job_and_a_second_start_is_a_conflict(
    alice_api: AsyncClient, alice: Rows, session: AsyncSession
) -> None:
    paper = await scanned(session, alice)
    await reviewed(session, paper)
    url = f"/materials/{paper.id}/transcription"

    started = await alice_api.post(url)
    assert started.status_code == 200
    assert (started.json()["status"], started.json()["pages_needed"]) == ("queued", [2, 3])

    again = await alice_api.post(url)
    assert again.status_code == 409
    assert ALREADY in again.text
    assert await jobs(session) == 1

    await session.execute(update(Job).where(Job.kind == TRANSCRIBE_PAGES).values(status="failed"))
    await session.commit()
    assert (await alice_api.get(url)).json()["status"] == "failed"
    assert (await alice_api.post(url)).status_code == 200  # "Try again"


async def test_an_own_script_and_ai_off_are_refused_with_their_reason(
    alice_api: AsyncClient, alice: Rows, session: AsyncSession
) -> None:
    paper = await scanned(session, alice)
    await reviewed(session, paper)
    url = f"/materials/{paper.id}/transcription"

    await alice_api.patch(f"/materials/{paper.id}", json={"allow_ai": False})
    assert (await alice_api.get(url)).json()["blocked"] == "ai_off"
    assert BLOCKED["ai_off"] in (await alice_api.post(url)).text

    await alice_api.patch(f"/materials/{paper.id}/paper", json={"own_submission": True})
    assert (await alice_api.get(url)).json()["blocked"] == "own_script"
    refused = await alice_api.post(url)
    assert refused.status_code == 422
    assert BLOCKED["own_script"] in refused.text
    assert await jobs(session) == 0


async def test_only_past_papers_have_a_transcription(
    alice_api: AsyncClient, alice: Rows, session: AsyncSession
) -> None:
    paper = await scanned(session, alice)
    await session.execute(update(Material).where(Material.id == paper.id).values(kind="notes"))
    await session.commit()
    assert (await alice_api.get(f"/materials/{paper.id}/transcription")).status_code == 404
    assert (await alice_api.post(f"/materials/{paper.id}/transcription")).status_code == 404


async def test_a_page_shows_its_transcription(
    alice_api: AsyncClient, alice: Rows, session: AsyncSession
) -> None:
    paper = await scanned(session, alice)
    await add_transcription(session, paper, 2, "Question 2 (5)")

    page = (await alice_api.get(f"/materials/{paper.id}/pages/2")).json()
    assert (page["text"], page["transcription"]) == ("", "Question 2 (5)")
    other = (await alice_api.get(f"/materials/{paper.id}/pages/1")).json()
    assert other["transcription"] is None
    status = (await alice_api.get(f"/materials/{paper.id}/transcription")).json()
    assert status["pages_done"] == [2]
