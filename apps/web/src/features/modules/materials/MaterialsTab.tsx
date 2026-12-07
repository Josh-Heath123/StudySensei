import {
  CircleAlert,
  CircleCheck,
  Clock,
  FileText,
  RotateCw,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { useId, useRef, useState, type DragEvent } from "react";

import { cn } from "@/lib/utils";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  MoreButton,
} from "@/ui/dropdown-menu";
import { Input } from "@/ui/input";
import { Label } from "@/ui/label";
import { NativeSelect } from "@/ui/native-select";

import { topicMapBusy, useTopicMap } from "../api";

import {
  useDeleteMaterial,
  useMaterials,
  useMaterialTopicStates,
  useTranscription,
  useRetryMaterial,
  useRetryMaterialTopics,
  type MaterialTopicState,
  useUpdateMaterial,
  useUploadMaterial,
  type Material,
} from "./api";
import {
  ACCEPT,
  checkFile,
  formatSize,
  guessKind,
  KIND_LABELS,
  KINDS,
  titleFrom,
  type MaterialKind,
} from "./kinds";
import { KindDialog } from "./KindDialog";
import { MaterialSearch } from "./MaterialSearch";
import { PagesDialog } from "./PagesDialog";
import { PaperDialog } from "./PaperDialog";
import { isTranscribing, progressText } from "./transcribing";
import {
  leftOutText,
  OWN_SCRIPT_HINT,
  paperChip,
  parseYear,
  SITTING_LABELS,
  SITTINGS,
  type Sitting,
} from "./paper";
import { pageDetails, statusText, topicStateText, type StatusText } from "./status";

type Staged = {
  key: string;
  file: File;
  kind: MaterialKind;
  title: string;
  allowAi: boolean;
  // Past papers only (sent when kind is past_paper).
  year: string;
  sitting: Sitting | "";
  ownSubmission: boolean;
  state: "waiting" | "uploading" | "failed";
  error?: string;
};

let nextKey = 0;

/** Upload a module's slides, notes and papers, and follow their processing. */
export function MaterialsTab({ moduleId }: { moduleId: string }) {
  const materials = useMaterials(moduleId);
  // Topic states refresh while the module's topic map is being built.
  const topicMap = useTopicMap(moduleId);
  const topicStates = useMaterialTopicStates(moduleId, topicMapBusy(topicMap.data));
  const upload = useUploadMaterial(moduleId);
  const [staged, setStaged] = useState<Staged[]>([]);
  const [refused, setRefused] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);

  function add(files: FileList | File[]) {
    const accepted: Staged[] = [];
    const problems: string[] = [];
    for (const file of Array.from(files)) {
      const problem = checkFile(file);
      if (problem) problems.push(problem);
      else
        accepted.push({
          key: String(nextKey++),
          file,
          kind: guessKind(file.name),
          title: titleFrom(file.name),
          allowAi: true,
          year: "",
          sitting: "",
          ownSubmission: false,
          state: "waiting",
        });
    }
    setRefused(problems);
    setStaged((current) => [...current, ...accepted]);
  }

  const change = (key: string, patch: Partial<Staged>) =>
    setStaged((current) => current.map((s) => (s.key === key ? { ...s, ...patch } : s)));

  async function uploadAll() {
    setBusy(true);
    // One at a time: each is up to 50 MB, and each result is shown on its own row.
    for (const item of staged) {
      const year = parseYear(item.year);
      if (item.kind === "past_paper" && "error" in year) {
        change(item.key, { state: "failed", error: year.error });
        continue;
      }
      change(item.key, { state: "uploading", error: undefined });
      try {
        await upload.mutateAsync({
          ...item,
          paper: {
            year: "value" in year ? year.value : null,
            sitting: item.sitting || null,
            ownSubmission: item.ownSubmission,
          },
        });
        setStaged((current) => current.filter((s) => s.key !== item.key));
      } catch (error) {
        change(item.key, { state: "failed", error: (error as Error).message });
      }
    }
    setBusy(false);
  }

  const rows = materials.data ?? [];

  return (
    <section aria-labelledby="materials-heading">
      <h2 id="materials-heading" className="type-h3 mb-4">
        Materials
      </h2>

      {rows.length > 0 && <MaterialSearch moduleId={moduleId} materials={rows} />}

      <DropZone onFiles={add} disabled={busy} />
      {refused.length > 0 && (
        <ul role="alert" className="text-danger mt-3 grid gap-1 text-sm">
          {refused.map((problem) => (
            <li key={problem}>{problem}</li>
          ))}
        </ul>
      )}

      {staged.length > 0 && (
        <div className="mt-6">
          <ul
            aria-label="Files to upload"
            className="surface-card divide-line divide-y rounded-xl px-4 sm:px-5"
          >
            {staged.map((item) => (
              <StagedRow
                key={item.key}
                item={item}
                disabled={busy}
                onChange={(patch) => change(item.key, patch)}
                onRemove={() => setStaged((current) => current.filter((s) => s.key !== item.key))}
              />
            ))}
          </ul>
          <Button className="mt-4" disabled={busy} onClick={() => void uploadAll()}>
            <Upload aria-hidden />
            {busy
              ? "Uploading…"
              : `Upload ${staged.length} ${staged.length === 1 ? "file" : "files"}`}
          </Button>
        </div>
      )}

      <div className="mt-8">
        {materials.isPending && <ListSkeleton />}
        {materials.isError && (
          <p role="alert" className="text-danger text-sm">
            {materials.error.message}
          </p>
        )}
        {materials.isSuccess && rows.length === 0 && staged.length === 0 && (
          <div className="surface-card flex items-center gap-4 rounded-xl p-5 sm:p-6">
            <span className="bg-accent-soft text-link grid size-11 shrink-0 place-items-center rounded-md">
              <FileText aria-hidden className="size-5" />
            </span>
            <p className="text-muted">No materials yet. Drop slides, notes or past papers above.</p>
          </div>
        )}
        {rows.length > 0 && (
          <ul
            aria-label="Materials"
            className="surface-card divide-line divide-y rounded-xl px-4 sm:px-5"
          >
            {rows.map((material) => (
              <MaterialRow
                key={material.id}
                material={material}
                moduleId={moduleId}
                topics={topicStates.data?.find((s) => s.material_id === material.id)}
              />
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

function DropZone({
  onFiles,
  disabled,
}: {
  onFiles: (files: FileList) => void;
  disabled: boolean;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const inputId = useId();

  const onDrop = (event: DragEvent) => {
    event.preventDefault();
    setOver(false);
    if (!disabled && event.dataTransfer.files.length > 0) onFiles(event.dataTransfer.files);
  };

  return (
    <div
      data-testid="drop-zone"
      onDragOver={(event) => {
        event.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={onDrop}
      className={cn(
        "grid justify-items-start gap-4 rounded-xl border-2 border-dashed p-5 transition-[background-color,border-color,box-shadow] sm:flex sm:items-center sm:p-6",
        over
          ? "border-ring bg-accent-soft ring-ring/30 ring-4"
          : "border-line-strong bg-subtle hover:border-ring",
      )}
    >
      <span
        className={cn(
          "text-link grid size-12 shrink-0 place-items-center rounded-lg",
          over ? "bg-surface" : "bg-accent-soft",
        )}
      >
        <Upload aria-hidden className="size-5" />
      </span>
      <p className="min-w-0 flex-1">
        <strong className="font-semibold">Drop files here</strong>{" "}
        <span className="text-muted">
          or choose them. PDF, PPTX, DOCX, MD, TXT, PNG or JPG, up to 50 MB each.
        </span>
      </p>
      <Button variant="outline" disabled={disabled} onClick={() => input.current?.click()}>
        Choose files
      </Button>
      <label htmlFor={inputId} className="sr-only">
        Files to upload
      </label>
      <input
        ref={input}
        id={inputId}
        type="file"
        multiple
        accept={ACCEPT}
        className="sr-only"
        tabIndex={-1}
        onChange={(event) => {
          if (event.target.files?.length) onFiles(event.target.files);
          event.target.value = ""; // so choosing the same file again still fires
        }}
      />
    </div>
  );
}

function StagedRow({
  item,
  disabled,
  onChange,
  onRemove,
}: {
  item: Staged;
  disabled: boolean;
  onChange: (patch: Partial<Staged>) => void;
  onRemove: () => void;
}) {
  const id = useId();
  const own = item.kind === "past_paper" && item.ownSubmission;
  return (
    <li className="grid gap-3 py-4" aria-label={item.file.name}>
      <div className="flex items-center justify-between gap-3">
        <p className="min-w-0 truncate text-sm font-medium">
          {item.file.name}{" "}
          <span className="text-muted font-normal">{formatSize(item.file.size)}</span>
        </p>
        <Button
          variant="ghost"
          size="icon-sm"
          disabled={disabled}
          onClick={onRemove}
          aria-label={`Remove ${item.file.name}`}
        >
          <X aria-hidden />
        </Button>
      </div>
      <div className="grid gap-3 sm:grid-cols-[2fr_1fr]">
        <div className="grid gap-1">
          <Label htmlFor={`${id}-title`}>Title</Label>
          <Input
            id={`${id}-title`}
            value={item.title}
            maxLength={200}
            disabled={disabled}
            onChange={(event) => onChange({ title: event.target.value })}
          />
        </div>
        <div className="grid gap-1">
          <Label htmlFor={`${id}-kind`}>Kind</Label>
          <NativeSelect
            id={`${id}-kind`}
            value={item.kind}
            disabled={disabled}
            onChange={(event) => onChange({ kind: event.target.value as MaterialKind })}
          >
            {KINDS.map((kind) => (
              <option key={kind} value={kind}>
                {KIND_LABELS[kind]}
              </option>
            ))}
          </NativeSelect>
        </div>
      </div>
      {item.kind === "past_paper" && (
        <div className="grid gap-3 sm:grid-cols-[1fr_2fr]">
          <div className="grid gap-1">
            <Label htmlFor={`${id}-year`}>Year</Label>
            <Input
              id={`${id}-year`}
              type="number"
              inputMode="numeric"
              min={1990}
              max={2100}
              placeholder="e.g. 2017"
              value={item.year}
              disabled={disabled}
              onChange={(event) => onChange({ year: event.target.value })}
            />
          </div>
          <div className="grid gap-1">
            <Label htmlFor={`${id}-sitting`}>Sitting</Label>
            <NativeSelect
              id={`${id}-sitting`}
              value={item.sitting}
              disabled={disabled}
              onChange={(event) => onChange({ sitting: event.target.value as Sitting | "" })}
            >
              <option value="">Not set</option>
              {SITTINGS.map((sitting) => (
                <option key={sitting} value={sitting}>
                  {SITTING_LABELS[sitting]}
                </option>
              ))}
            </NativeSelect>
          </div>
        </div>
      )}
      <div className="flex flex-wrap gap-x-6 gap-y-2">
        {item.kind === "past_paper" && (
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              className="accent-primary size-5"
              checked={item.ownSubmission}
              disabled={disabled}
              onChange={(event) =>
                onChange(
                  event.target.checked
                    ? { ownSubmission: true, allowAi: false }
                    : { ownSubmission: false },
                )
              }
            />
            This is my own answered script
          </label>
        )}
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            className="accent-primary size-5"
            checked={item.allowAi && !own}
            disabled={disabled || own}
            aria-describedby={own ? `${id}-own` : undefined}
            onChange={(event) => onChange({ allowAi: event.target.checked })}
          />
          Allow AI processing
        </label>
      </div>
      {own && (
        <p id={`${id}-own`} className="text-muted -mt-1 text-xs">
          {OWN_SCRIPT_HINT}
        </p>
      )}
      {item.state === "uploading" && <p className="text-muted text-sm">Uploading…</p>}
      {item.state === "failed" && (
        <p role="alert" className="text-danger text-sm">
          Not uploaded: {item.error}
        </p>
      )}
    </li>
  );
}

function MaterialRow({
  material,
  moduleId,
  topics,
}: {
  material: Material;
  moduleId: string;
  /** Present only for materials whose topics the AI finds. */
  topics?: MaterialTopicState;
}) {
  const update = useUpdateMaterial(moduleId);
  const retry = useRetryMaterial(moduleId);
  const retryTopics = useRetryMaterialTopics(moduleId);
  const topicLine = topics ? topicStateText(topics) : null;
  const remove = useDeleteMaterial(moduleId);
  const [deleting, setDeleting] = useState(false);
  const [viewing, setViewing] = useState(false);
  const [dialog, setDialog] = useState<"paper" | "kind" | null>(null);
  const paper = material.paper;
  const chip = paper ? paperChip(paper) : null;
  const ownScript = paper?.own_submission ?? false;
  const status = statusText(material);
  // One muted line of file facts; the kind sits by the title, the state in the chip.
  const details = [
    material.original_filename,
    formatSize(material.size_bytes),
    ...pageDetails(material),
  ];

  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-2 py-4" aria-label={material.title}>
      <div className="min-w-0 flex-1 max-sm:basis-full">
        <p className="flex min-w-0 items-baseline gap-2">
          <span className="text-sm font-medium break-words sm:truncate">{material.title}</span>
          <span className="text-muted shrink-0 text-xs">{KIND_LABELS[material.kind]}</span>
        </p>
        <p className="text-muted mt-0.5 flex flex-wrap gap-x-3 text-xs">
          {details.map((detail) => (
            <span key={detail}>{detail}</span>
          ))}
        </p>
        {paper && (
          <p className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
            {chip ? (
              <Badge variant="secondary">{chip}</Badge>
            ) : (
              <button
                type="button"
                className="text-link cursor-pointer font-medium underline-offset-2 hover:underline"
                onClick={() => setDialog("paper")}
              >
                Add year and sitting
              </button>
            )}
            {ownScript && <span className="text-muted">Own script: never sent to AI</span>}
            {paper.excluded_page_count > 0 && (
              <span className="text-muted">{leftOutText(paper.excluded_page_count)}</span>
            )}
          </p>
        )}
        <StatusChip material={material} status={status} />
        {paper && <TranscriptionLine material={material} />}
        {topicLine && (
          <p
            className={cn(
              "mt-0.5 text-xs",
              topicLine.tone === "danger" && "text-danger",
              topicLine.tone === "muted" && "text-muted",
            )}
          >
            {topicLine.text}
          </p>
        )}
        {retryTopics.isError && (
          <p role="alert" className="text-danger mt-0.5 text-xs">
            {retryTopics.error.message}
          </p>
        )}
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          className="accent-primary size-5"
          checked={material.allow_ai}
          disabled={update.isPending || ownScript}
          onChange={(event) =>
            update.mutate({ id: material.id, changes: { allow_ai: event.target.checked } })
          }
        />
        Allow AI
      </label>
      {material.status === "ready" && (
        <Button
          variant="outline"
          size="sm"
          aria-label={`View ${material.title}`}
          onClick={() => setViewing(true)}
        >
          View
        </Button>
      )}
      {topics?.state === "failed" && (
        <Button
          variant="outline"
          size="sm"
          disabled={retryTopics.isPending}
          onClick={() => retryTopics.mutate(material.id)}
          aria-label={`Retry topics for ${material.title}`}
        >
          Retry topics
        </Button>
      )}
      {material.status === "failed" && (
        <Button
          variant="outline"
          size="sm"
          disabled={retry.isPending}
          onClick={() => retry.mutate(material.id)}
        >
          Retry
        </Button>
      )}
      <DropdownMenu>
        <MoreButton label={`Actions for ${material.title}`} />
        <DropdownMenuContent>
          {paper && (
            <DropdownMenuItem onSelect={() => setDialog("paper")}>Paper details</DropdownMenuItem>
          )}
          <DropdownMenuItem onSelect={() => setDialog("kind")}>Change kind</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <Button
        variant="ghost"
        size="icon-sm"
        onClick={() => setDeleting(true)}
        aria-label={`Delete ${material.title}`}
      >
        <Trash2 aria-hidden />
      </Button>
      {viewing && <PagesDialog material={material} onClose={() => setViewing(false)} />}
      {dialog === "paper" && (
        <PaperDialog material={material} moduleId={moduleId} onClose={() => setDialog(null)} />
      )}
      {dialog === "kind" && (
        <KindDialog material={material} moduleId={moduleId} onClose={() => setDialog(null)} />
      )}
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={`Delete ${material.title}?`}
        description="The file is deleted too, unless another of your modules has the same file."
        confirmLabel="Delete material"
        onConfirm={() => remove.mutateAsync(material.id)}
      />
    </li>
  );
}

/** The processing state as a chip: its words say it, the colour and icon only echo them. */
/** "Transcribing: 3 of 9 pages" on a past paper's row while its scanned pages are read. */
function TranscriptionLine({ material }: { material: Material }) {
  const paper = material.paper;
  // Only papers that can have something to transcribe ask (one request per such paper).
  const asks =
    material.status === "ready" &&
    material.allow_ai &&
    !(paper?.own_submission ?? false) &&
    (material.scanned_page_count ?? 0) > 0;
  const transcription = useTranscription(material.id, asks);
  const t = transcription.data;
  if (!t) return null;
  if (isTranscribing(t)) {
    return (
      <p role="status" className="mt-0.5 text-xs">
        {progressText(t)}
      </p>
    );
  }
  if (t.status === "failed") {
    return <p className="text-danger mt-0.5 text-xs">Transcription stopped: see Paper details</p>;
  }
  return null;
}

function StatusChip({ material, status }: { material: Material; status: StatusText }) {
  const Icon =
    status.tone === "danger"
      ? CircleAlert
      : status.tone === "ink"
        ? CircleCheck
        : material.retrying
          ? RotateCw
          : Clock;
  const variant =
    status.tone === "danger" ? "destructive" : status.tone === "ink" ? "success" : "secondary";
  return (
    <p className="mt-1.5">
      <Badge role="status" variant={variant} className="justify-start text-left whitespace-normal">
        <Icon aria-hidden className="size-3.5 shrink-0" />
        {status.text}
      </Badge>
    </p>
  );
}

/** Rows shaped like the materials list, while it loads. */
function ListSkeleton() {
  return (
    <div aria-busy="true" className="surface-card divide-line divide-y rounded-xl px-4 sm:px-5">
      <p className="sr-only">Loading…</p>
      {[0, 1, 2].map((row) => (
        <div key={row} aria-hidden className="flex items-center gap-4 py-4">
          <div className="grid flex-1 gap-2">
            <div className="skeleton h-4 w-2/5" />
            <div className="skeleton h-3 w-3/5" />
            <div className="skeleton h-5 w-20 rounded-sm" />
          </div>
          <div className="skeleton hidden h-9 w-16 sm:block" />
          <div className="skeleton size-9" />
        </div>
      ))}
    </div>
  );
}
