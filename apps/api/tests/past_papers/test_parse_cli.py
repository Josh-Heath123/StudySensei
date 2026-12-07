"""The parse CLI prints counts, flags and codes only: never titles or text."""

import io

from sqlalchemy.ext.asyncio import AsyncSession

from app.past_papers.parse import dry_run, list_papers
from tests.academics.conftest import Rows
from tests.past_papers.conftest import add_paper, add_transcription, reviewed

LONG = "Question 1 asks about an invented SECRET firewall rule. " * 5


async def test_list_and_dry_run_print_no_titles_or_text(session: AsyncSession, alice: Rows) -> None:
    paper = await add_paper(
        session, alice.user, alice.module, "SECRET TITLE", texts=[LONG, ""], scanned=frozenset({2})
    )
    paper_id, user_id = paper.id, alice.user.id
    await reviewed(session, paper)

    listed, blocked = io.StringIO(), io.StringIO()
    await list_papers(session, user_id, listed)
    await dry_run(session, paper_id, user_id, blocked)
    assert listed.getvalue().splitlines()[1].split("\t") == [
        str(paper_id), "2017", "test_1", "not_parsed", "0", "1", "transcribe_first",
    ]  # fmt: skip
    assert blocked.getvalue() == "Would send nothing (transcribe_first).\n"

    await add_transcription(session, paper, 2, "Question 2 SECRET (5)")
    planned = io.StringIO()
    await dry_run(session, paper_id, user_id, planned)
    assert planned.getvalue() == f"Would send 2 pages, {len(LONG) + 21} characters.\n"
    assert "SECRET" not in listed.getvalue() + blocked.getvalue() + planned.getvalue()
