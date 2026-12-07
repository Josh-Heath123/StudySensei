"""Past-paper parsing eval: ``uv run --directory apps/api python -m evals.pastpapers cos330``.

Reads the questions the app stored for the module's past papers (``app.past_papers.parse``
runs them first) from the dev database and scores them against ``pastpapers/<name>.yaml``,
papers matched by year and sitting, with spike S2's metrics:

- **Segmentation:** a key part counts when a stored question with marks (a leaf) has its
  number and its marks; missing and extra parts too. Target: 90 % exact (S2: 98.1 %).
- **Classification:** chapter, subtopic and type agreement over ALL key parts (unanswered
  counts as disagreement), S2's figure over the parts answered (S2: 88.1 %), and the
  strong-only figures. Target: 80 % chapter agreement over all parts.
- **Totals:** whether the total the model read matches the printed one.
- **Checks** raised per paper (counts by kind), **calls** by purpose, model and outcome from
  ``ai_usage``, and whether segmentation B was needed.

Read only, no AI calls. Writes numbers and part numbers only to
``evals/results/pastpapers-<name>.json``; never question text, anchors, titles or pages.
"""

import argparse
import asyncio
import json
import sys
import uuid
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select

from app.jobs.kinds import PARSE_PAPER
from app.jobs.tasks.parse_paper import PURPOSE_CLASSIFY, PURPOSE_SEGMENT, PURPOSE_SEGMENT_PAGE
from app.models import AIUsage, Job, PastPaper, PastQuestion, PastQuestionTopic, Topic
from app.services.past_papers.questions import questions_view
from evals.common import EVALS_DIR, dev_session, find_module
from evals.pastpapers.scoring import (
    CHAPTER_TARGET,
    SEGMENTATION_TARGET,
    add_scores,
    classification_summary,
)
from evals.transcription.scoring import year_and_sitting
from spikes.s2_pastpapers.key import load_key
from spikes.s2_pastpapers.metrics import (
    ClassificationScore,
    Classified,
    KeyPart,
    Predicted,
    normalise,
    pct,
    score_classification,
    score_segmentation,
)

RESULTS = EVALS_DIR / "results"
PURPOSES = (PURPOSE_SEGMENT, PURPOSE_SEGMENT_PAGE, PURPOSE_CLASSIFY)
TURNED_AWAY = ("rate_limited", "overloaded", "too_large")


async def run(name: str) -> int:
    key = load_key(name)
    async with dev_session() as session:
        module_id, user_id = await find_module(session, key.module)
        topics = {
            t.id: t
            for t in await session.scalars(
                select(Topic).where(Topic.module_id == module_id, Topic.user_id == user_id)
            )
        }

        def chapter_of(topic_id: uuid.UUID) -> str:
            t = topics[topic_id]
            while t.parent_id is not None and t.parent_id in topics:
                t = topics[t.parent_id]
            return t.name

        papers = {
            (year, sitting): (material_id, ai_total)
            for material_id, year, sitting, ai_total in (
                await session.execute(
                    select(
                        PastPaper.material_id, PastPaper.year, PastPaper.sitting, PastPaper.ai_total
                    ).where(PastPaper.module_id == module_id, PastPaper.user_id == user_id)
                )
            ).all()
        }
        per_paper: dict[str, Any] = {}
        seg_exact = seg_parts = seg_missing = seg_extra = 0
        totals_right = totals_printed = 0
        cls_total = ClassificationScore(0, 0, 0, 0, 0, 0, 0, 0)
        all_parts: list[KeyPart] = []
        checks_total: Counter[str] = Counter()
        for paper in key.papers:
            found = papers.get(year_and_sitting(paper.label))
            if found is None:
                raise SystemExit(f"{paper.label}: no past paper with that year and sitting.")
            material_id, ai_total = found
            rows = list(
                await session.scalars(
                    select(PastQuestion)
                    .where(PastQuestion.material_id == material_id, PastQuestion.user_id == user_id)
                    .order_by(PastQuestion.position)
                )
            )
            parents = {q.parent_id for q in rows}
            leaves = [q for q in rows if q.id not in parents]
            ranked: dict[uuid.UUID, list[uuid.UUID]] = {}
            for question_id, topic_id in await session.execute(
                select(PastQuestionTopic.question_id, PastQuestionTopic.topic_id)
                .join(PastQuestion, PastQuestion.id == PastQuestionTopic.question_id)
                .where(PastQuestion.material_id == material_id)
                .order_by(PastQuestionTopic.rank)
            ):
                ranked.setdefault(question_id, []).append(topic_id)

            segmentation = score_segmentation(
                paper.parts,
                [Predicted(q.number, float(q.marks or 0), q.page) for q in leaves],
                printed_total=paper.printed_total,
                predicted_total=float(ai_total) if ai_total is not None else None,
            )
            chapters = {t.name for t in topics.values() if t.parent_id is None}
            classified = {
                normalise(q.number): Classified(
                    q.number,
                    chapter_of(ranked[q.id][0]),
                    tuple(topics[t].name for t in ranked[q.id] if topics[t].name not in chapters),
                    q.type or "",
                )
                for q in leaves
                if ranked.get(q.id)
            }
            classification = score_classification(paper.parts, classified)
            add_scores(cls_total, classification)
            all_parts += paper.parts
            view = await questions_view(session, material_id, user_id=user_id)
            kinds = Counter(c.kind for c in view.checks)
            checks_total.update(kinds)
            per_paper[paper.label] = {
                "segmentation": {
                    "parts": segmentation.parts,
                    "stored_leaves": len(leaves),
                    "exact": segmentation.exact,
                    "exact_pct": segmentation.exact_pct,
                    "marks_wrong": segmentation.number_only,
                    "missing": segmentation.missing,
                    "extra": segmentation.extra,
                    "page_right": segmentation.page_right,
                    "total_right": segmentation.total_right,
                    # Part numbers only (no text).
                    "mismatches": segmentation.mismatches,
                },
                "classification": classification_summary(classification, paper.parts),
                "checks": dict(sorted(kinds.items())),
            }
            seg_exact += segmentation.exact
            seg_parts += segmentation.parts
            seg_missing += segmentation.missing
            seg_extra += segmentation.extra
            if segmentation.total_right is not None:
                totals_printed += 1
                totals_right += segmentation.total_right

        usage = (
            await session.execute(
                select(
                    Job.payload,
                    AIUsage.purpose,
                    AIUsage.provider,
                    AIUsage.model,
                    AIUsage.outcome,
                    func.count(),
                )
                .join(Job, Job.id == AIUsage.job_id)
                .where(
                    AIUsage.user_id == user_id,
                    AIUsage.purpose.in_(PURPOSES),
                    Job.kind == PARSE_PAPER,
                )
                .group_by(
                    Job.payload,
                    AIUsage.purpose,
                    AIUsage.provider,
                    AIUsage.model,
                    AIUsage.outcome,
                )
            )
        ).all()

    label_of = {str(material_id): label for label, (material_id, _) in (
        (p.label, papers[year_and_sitting(p.label)]) for p in key.papers
    )}  # fmt: skip
    models: dict[str, dict[str, dict[str, int]]] = {}
    calls = turned_away = 0
    b_used: dict[str, bool] = {label: False for label in per_paper}
    for payload, purpose, provider, model, outcome, count in usage:
        material = payload.get("material_id")
        route = f"{provider}/{model}"
        outcomes = models.setdefault(purpose, {}).setdefault(route, {})
        outcomes[outcome] = outcomes.get(outcome, 0) + count
        label = label_of.get(material)
        if outcome in TURNED_AWAY:
            turned_away += count
            if label:
                per_paper[label]["turned_away"] = per_paper[label].get("turned_away", 0) + count
        else:
            calls += count
            if label:
                per_paper[label]["calls"] = per_paper[label].get("calls", 0) + count
        if purpose == PURPOSE_SEGMENT_PAGE and material in label_of:
            b_used[label_of[material]] = True
    for label, used in b_used.items():
        per_paper[label]["segmentation_b"] = used

    overall_cls = classification_summary(cls_total, all_parts)
    exact_pct = pct(seg_exact, seg_parts)
    summary: dict[str, Any] = {
        "eval": f"pastpapers-{name}",
        "date": datetime.now(UTC).date().isoformat(),
        "targets": {"exact_pct": SEGMENTATION_TARGET, "chapter_pct": CHAPTER_TARGET},
        "s2": {"exact_pct": 98.1, "chapter_pct_answered": 88.1},
        "papers": per_paper,
        "overall": {
            "segmentation": {
                "parts": seg_parts,
                "exact": seg_exact,
                "exact_pct": exact_pct,
                "missing": seg_missing,
                "extra": seg_extra,
                "totals_right": totals_right,
                "totals_printed": totals_printed,
            },
            "classification": overall_cls,
            "checks": dict(sorted(checks_total.items())),
            "segmentation_b_papers": sum(b_used.values()),
        },
        "models": models,
        "calls": calls,
        "turned_away": turned_away,
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"pastpapers-{name}.json"
    path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    for label, row in per_paper.items():
        s, c = row["segmentation"], row["classification"]
        print(
            f"{label}: exact {s['exact']}/{s['parts']} (missing {s['missing']}, extra "
            f"{s['extra']}), chapter {c['chapter_agree']}/{c['parts']}, subtopic "
            f"{c['subtopic_agree']}, type {c['type_agree']}, B {row['segmentation_b']}"
        )
    print(
        f"Overall: exact {exact_pct} % ({seg_exact}/{seg_parts}), chapter "
        f"{overall_cls['chapter_pct']} % of all parts ({overall_cls['chapter_pct_answered']} "
        f"% of answered), subtopic {overall_cls['subtopic_pct']} %, type "
        f"{overall_cls['type_pct']} %\nTotals right {totals_right}/{totals_printed}; calls "
        f"{calls} ({turned_away} turned away)\nWritten: {path}"
    )
    met = (exact_pct or 0) >= SEGMENTATION_TARGET and (
        overall_cls["chapter_pct"] or 0
    ) >= CHAPTER_TARGET
    return 0 if met else 1


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.pastpapers", description=__doc__)
    parser.add_argument("name", help="the eval's name, e.g. cos330 (pastpapers/<name>.yaml)")
    return asyncio.run(run(parser.parse_args(argv).name))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
