import { useId, useState } from "react";

import { Button } from "@/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import { Input } from "@/ui/input";
import { Label } from "@/ui/label";
import { NativeSelect } from "@/ui/native-select";

import { usePages, usePaper, useUpdatePaper, type Material, type PastPaper } from "./api";
import { PagesDialog } from "./PagesDialog";
import { QuestionsSection } from "./Questions";
import { ScannedPages } from "./Transcription";
import {
  LEAVE_OUT_HINT,
  leftOutText,
  OWN_SCRIPT_HINT,
  parseTotal,
  parseYear,
  SITTING_LABELS,
  SITTINGS,
  type Sitting,
} from "./paper";

/** A past paper's year, sitting, printed total, own-script flag and pages to leave out. */
export function PaperDialog({
  material,
  moduleId,
  onClose,
}: {
  material: Material;
  moduleId: string;
  onClose: () => void;
}) {
  const paper = usePaper(material.id);

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Paper details</DialogTitle>
          <DialogDescription>{material.title}</DialogDescription>
        </DialogHeader>
        {paper.isPending && (
          <div aria-busy="true" className="grid gap-3">
            <p className="sr-only">Loading…</p>
            <div aria-hidden className="skeleton h-9" />
            <div aria-hidden className="skeleton h-9" />
            <div aria-hidden className="skeleton h-32" />
          </div>
        )}
        {paper.isError && (
          <p role="alert" className="text-danger text-sm">
            {paper.error.message}
          </p>
        )}
        {paper.data && (
          <PaperForm material={material} moduleId={moduleId} paper={paper.data} onDone={onClose} />
        )}
      </DialogContent>
    </Dialog>
  );
}

function PaperForm({
  material,
  moduleId,
  paper,
  onDone,
}: {
  material: Material;
  moduleId: string;
  paper: PastPaper;
  onDone: () => void;
}) {
  const id = useId();
  const save = useUpdatePaper(moduleId, material.id);
  const pages = usePages(material.id);
  const [year, setYear] = useState(paper.year === null ? "" : String(paper.year));
  const [sitting, setSitting] = useState<Sitting | "">(paper.sitting ?? "");
  const [total, setTotal] = useState(
    paper.printed_total === null ? "" : String(paper.printed_total),
  );
  const [own, setOwn] = useState(paper.own_submission);
  const [excluded, setExcluded] = useState(() => new Set(paper.excluded_pages));
  const [viewing, setViewing] = useState<number | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  // Every page the paper has: the page count once it's read, else the extracted pages.
  const pageNumbers =
    material.page_count !== null
      ? Array.from({ length: material.page_count }, (_, i) => i + 1)
      : (pages.data?.map((p) => p.page_number) ?? []);
  const canView = material.status === "ready";

  function toggle(page: number, leaveOut: boolean) {
    setExcluded((current) => {
      const next = new Set(current);
      if (leaveOut) next.add(page);
      else next.delete(page);
      return next;
    });
  }

  async function submit() {
    const parsedYear = parseYear(year);
    const parsedTotal = parseTotal(total);
    if ("error" in parsedYear) return setProblem(parsedYear.error);
    if ("error" in parsedTotal) return setProblem(parsedTotal.error);
    setProblem(null);
    try {
      await save.mutateAsync({
        year: parsedYear.value,
        sitting: sitting || null,
        printed_total: parsedTotal.value,
        own_submission: own,
        excluded_pages: [...excluded].sort((a, b) => a - b),
      });
      onDone();
    } catch (error) {
      setProblem((error as Error).message);
    }
  }

  return (
    <>
      <form
        className="grid gap-5"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <div className="grid gap-3 sm:grid-cols-3">
          <div className="grid gap-1">
            <Label htmlFor={`${id}-year`}>Year</Label>
            <Input
              id={`${id}-year`}
              inputMode="numeric"
              placeholder="e.g. 2017"
              value={year}
              onChange={(event) => setYear(event.target.value)}
            />
          </div>
          <div className="grid gap-1">
            <Label htmlFor={`${id}-sitting`}>Sitting</Label>
            <NativeSelect
              id={`${id}-sitting`}
              value={sitting}
              onChange={(event) => setSitting(event.target.value as Sitting | "")}
            >
              <option value="">Not set</option>
              {SITTINGS.map((s) => (
                <option key={s} value={s}>
                  {SITTING_LABELS[s]}
                </option>
              ))}
            </NativeSelect>
          </div>
          <div className="grid gap-1">
            <Label htmlFor={`${id}-total`}>Printed total</Label>
            <Input
              id={`${id}-total`}
              inputMode="decimal"
              placeholder="e.g. 50"
              value={total}
              onChange={(event) => setTotal(event.target.value)}
            />
          </div>
        </div>

        <div className="grid gap-1">
          <label className="flex items-center gap-2 text-sm font-medium">
            <input
              type="checkbox"
              className="accent-primary size-5"
              checked={own}
              onChange={(event) => setOwn(event.target.checked)}
            />
            This is my own answered script
          </label>
          <p className="text-muted pl-7 text-xs">
            {OWN_SCRIPT_HINT}
            {own && !paper.own_submission && " Saving turns AI off for it."}
          </p>
        </div>

        <fieldset className="grid gap-2">
          <legend className="text-sm font-medium">Pages to leave out</legend>
          <p className="text-muted text-xs">{LEAVE_OUT_HINT}</p>
          <p aria-live="polite" className="text-sm font-medium">
            {leftOutText(excluded.size)}
          </p>
          {pageNumbers.length === 0 ? (
            <p className="text-muted text-sm">
              {pages.isPending ? "Loading pages…" : "The pages appear here once the file is read."}
            </p>
          ) : (
            <ul
              aria-label="Pages"
              className="divide-line border-line grid max-h-[40vh] divide-y overflow-y-auto rounded-lg border px-3"
            >
              {pageNumbers.map((page) => (
                <li key={page} className="flex min-h-11 items-center justify-between gap-3">
                  <label className="flex items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      className="accent-primary size-5"
                      checked={excluded.has(page)}
                      onChange={(event) => toggle(page, event.target.checked)}
                    />
                    Leave out page {page}
                  </label>
                  {canView && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      aria-label={`View page ${page}`}
                      onClick={() => setViewing(page)}
                    >
                      View
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </fieldset>

        <ScannedPages material={material} />

        <QuestionsSection material={material} />

        {problem && (
          <p role="alert" className="text-danger text-sm">
            {problem}
          </p>
        )}
        <DialogFooter>
          <Button type="button" variant="outline" onClick={onDone} disabled={save.isPending}>
            Cancel
          </Button>
          <Button type="submit" disabled={save.isPending}>
            {save.isPending ? "Saving…" : "Save"}
          </Button>
        </DialogFooter>
      </form>
      {viewing !== null && (
        <PagesDialog material={material} initialPage={viewing} onClose={() => setViewing(null)} />
      )}
    </>
  );
}
