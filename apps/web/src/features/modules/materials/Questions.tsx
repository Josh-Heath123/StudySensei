import { Button } from "@/ui/button";

import { useQuestions, useStartParse, type Material } from "./api";
import {
  checkText,
  depths,
  isParsing,
  marksLine,
  NOT_YET_COUNTED,
  PARSE_CONSENT,
  TYPE_LABELS,
  type Questions,
} from "./finding";

/** Paper details' "Questions": find them with AI, then a read-only list with its checks
 * (ADR 0037). Correcting them is the next step. */
export function QuestionsSection({ material }: { material: Material }) {
  const found = useQuestions(material.id);
  const start = useStartParse(material.id);
  const q = found.data;
  if (!q) return null;
  const heading = `questions-${material.id}`;
  const failed = !isParsing(q) && (q.job === "failed" || q.parse_status === "failed");

  return (
    <section aria-labelledby={heading} className="grid gap-2">
      <h3 id={heading} className="text-sm font-medium">
        Questions
      </h3>
      {isParsing(q) ? (
        <p role="status" aria-live="polite" className="text-sm">
          Finding questions…
        </p>
      ) : failed && !q.blocked ? (
        <div className="grid justify-items-start gap-2">
          <p role="alert" className="text-danger text-sm">
            {q.parse_error}
          </p>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={start.isPending}
            onClick={() => start.mutate()}
          >
            Try again
          </Button>
        </div>
      ) : q.questions.length === 0 ? (
        q.blocked ? (
          <p className="text-muted text-sm">{q.blocked}</p>
        ) : (
          <div className="grid justify-items-start gap-2">
            <p className="text-muted text-xs">{PARSE_CONSENT}</p>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={start.isPending}
              onClick={() => start.mutate()}
            >
              {start.isPending ? "Starting…" : "Find questions"}
            </Button>
          </div>
        )
      ) : null}
      {start.isError && (
        <p role="alert" className="text-danger text-sm">
          {start.error.message}
        </p>
      )}
      {q.questions.length > 0 && !isParsing(q) && <FoundQuestions q={q} />}
    </section>
  );
}

function FoundQuestions({ q }: { q: Questions }) {
  const depth = depths(q.questions);
  return (
    <div className="grid gap-3">
      <p className="text-sm">{marksLine(q)}</p>
      {q.checks.length > 0 && (
        <ul aria-label="Things to check" className="grid gap-1">
          {q.checks.map((check) => (
            <li
              key={check.kind}
              className={check.level === "warning" ? "text-muted text-sm" : "text-warning text-sm"}
            >
              {checkText(check)}
            </li>
          ))}
        </ul>
      )}
      <ul
        aria-label="Questions found"
        className="divide-line border-line flex max-h-[40vh] flex-col divide-y overflow-y-auto rounded-lg border px-3"
      >
        {q.questions.map((question) => {
          const topic = question.topics[0]?.name;
          const details = [
            question.marks != null ? `${question.marks} marks` : null,
            `page ${question.page}`,
            question.type ? TYPE_LABELS[question.type] : null,
            topic,
          ].filter(Boolean);
          return (
            <li
              key={question.id}
              className="grid min-h-11 shrink-0 grid-cols-[3.5rem_1fr] items-baseline gap-x-2 py-2 text-sm"
              style={{ paddingLeft: `${(depth.get(question.id) ?? 0) * 1.25}rem` }}
            >
              <span className="font-medium tabular-nums">{question.number}</span>
              <span className="text-muted">{details.join(" · ")}</span>
            </li>
          );
        })}
      </ul>
      <p className="text-muted text-xs">{NOT_YET_COUNTED}</p>
    </div>
  );
}
