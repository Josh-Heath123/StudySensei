"""Transcription eval: ``uv run --directory apps/api python -m evals.transcription cos330``.

Reads each stored transcription of the module's past papers from the dev database through
``paper_pages_for_prompt`` (what task 3 will see) and scores every key part on a transcribed
page: is its label there, and are its marks (spike S2's ``label_found`` and ``marks_found``,
against ``evals/pastpapers/<name>.yaml``, papers matched by year and sitting). Also counts the
calls in ``ai_usage`` (purpose ``past_paper_transcribe``) and the redaction tokens in the stored
text. Read only, no AI calls. Writes numbers only to ``evals/results/transcription-<name>.json``;
never prints or writes transcription text, titles or page contents.
"""

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select

from app.ai.sources import paper_pages_for_prompt
from app.jobs.tasks.transcribe_pages import PURPOSE
from app.models import AIUsage, PageTranscription, PastPaper
from evals.common import EVALS_DIR, dev_session, find_module
from evals.transcription.scoring import overall, redaction_counts, score_paper, year_and_sitting
from spikes.s2_pastpapers.key import load_key

RESULTS = EVALS_DIR / "results"
TURNED_AWAY = ("rate_limited", "overloaded", "too_large")
TARGET = 59


async def run(name: str) -> int:
    key = load_key(name)
    async with dev_session() as session:
        module_id, user_id = await find_module(session, key.module)
        papers = {
            (year, sitting): material_id
            for material_id, year, sitting in (
                await session.execute(
                    select(PastPaper.material_id, PastPaper.year, PastPaper.sitting).where(
                        PastPaper.module_id == module_id, PastPaper.user_id == user_id
                    )
                )
            ).all()
        }
        scored: dict[str, dict[str, Any]] = {}
        stored: list[str] = []
        for paper in key.papers:
            material_id = papers.get(year_and_sitting(paper.label))
            if material_id is None:
                raise SystemExit(f"{paper.label}: no past paper with that year and sitting.")
            rows = (
                await session.execute(
                    select(PageTranscription.page_number, PageTranscription.text).where(
                        PageTranscription.material_id == material_id,
                        PageTranscription.user_id == user_id,
                    )
                )
            ).all()
            stored += [text for _, text in rows]
            transcribed = {number for number, _ in rows}
            texts: dict[int, str] = {}
            if transcribed:
                _, pages = await paper_pages_for_prompt(session, material_id, user_id=user_id)
                texts = {p.page_number: p.text for p in pages if p.page_number in transcribed}
            scored[paper.label] = score_paper(paper.parts, texts)
        usage = (
            await session.execute(
                select(AIUsage.provider, AIUsage.model, AIUsage.outcome, func.count())
                .where(AIUsage.user_id == user_id, AIUsage.purpose == PURPOSE)
                .group_by(AIUsage.provider, AIUsage.model, AIUsage.outcome)
            )
        ).all()

    models: dict[str, dict[str, int]] = {}
    for provider, model, outcome, count in usage:
        models.setdefault(f"{provider}/{model}", {})[outcome] = count
    calls = sum(count for *_, count in usage)
    turned_away = sum(count for *_, outcome, count in usage if outcome in TURNED_AWAY)
    total = overall(scored)
    redactions = redaction_counts(stored)
    summary: dict[str, Any] = {
        "eval": f"transcription-{name}",
        "date": datetime.now(UTC).date().isoformat(),
        "target": {"labels": TARGET, "marks": TARGET},
        "papers": scored,
        "overall": total,
        "models": models,
        "calls": calls,
        "turned_away": turned_away,
        "redactions": redactions,
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"transcription-{name}.json"
    path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    for label, row in scored.items():
        print(
            f"{label}: {row['pages']} pages, {row['parts']} parts, "
            f"labels {row['labels_found']}, marks {row['marks_found']}"
        )
    print(
        f"Overall: labels {total['labels_found']}/{total['parts']}, "
        f"marks {total['marks_found']}/{total['parts']} (target {TARGET}/{TARGET})\n"
        f"Calls {calls} ({turned_away} turned away); redactions {redactions}\n"
        f"Written: {path}"
    )
    return 0 if total["labels_found"] >= TARGET and total["marks_found"] >= TARGET else 1


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.transcription", description=__doc__)
    parser.add_argument("name", help="the eval's name, e.g. cos330 (pastpapers/<name>.yaml)")
    return asyncio.run(run(parser.parse_args(argv).name))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
