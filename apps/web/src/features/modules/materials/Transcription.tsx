import { useEffect, useRef, useState } from "react";

import { Button } from "@/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";

import { materialFileUrl, useStartTranscription, useTranscription, type Material } from "./api";
import { openPdf, PdfRenderCancelled, type PdfDocument } from "./pdf";
import {
  BLOCKED_TEXT,
  hasScannedPages,
  isTranscribing,
  pagesText,
  progressText,
  TRANSCRIBE_CONSENT,
} from "./transcribing";

/** Paper details' "Scanned pages": how many have no readable text, and transcribing them. */
export function ScannedPages({ material }: { material: Material }) {
  const transcription = useTranscription(material.id);
  const start = useStartTranscription(material.id);
  const [confirming, setConfirming] = useState(false);
  const t = transcription.data;
  if (!t || !hasScannedPages(t)) return null;
  const needed = t.pages_needed.length;
  const running = isTranscribing(t);

  return (
    <section aria-labelledby={`scanned-${material.id}`} className="grid gap-2">
      <h3 id={`scanned-${material.id}`} className="text-sm font-medium">
        Scanned pages
      </h3>
      {running ? (
        <p role="status" aria-live="polite" className="text-sm">
          {progressText(t)}
        </p>
      ) : t.status === "failed" ? (
        <div className="grid justify-items-start gap-2">
          <p role="alert" className="text-danger text-sm">
            {t.error}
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
      ) : needed > 0 ? (
        <div className="grid justify-items-start gap-2">
          <p className="text-sm">
            {needed === 1 ? "1 page has" : `${needed} pages have`} no readable text. Transcribe{" "}
            {needed === 1 ? "it" : "them"} with AI to use this paper.
          </p>
          <Button type="button" variant="outline" size="sm" onClick={() => setConfirming(true)}>
            Transcribe {pagesText(needed)}…
          </Button>
        </div>
      ) : t.blocked && t.blocked !== "nothing_to_do" ? (
        <>
          <p className="text-sm">Some pages have no readable text.</p>
          <p className="text-muted text-sm">{BLOCKED_TEXT[t.blocked]}</p>
        </>
      ) : (
        <p className="text-muted text-sm">{pagesText(t.pages_done.length)} transcribed by AI.</p>
      )}
      {t.pages_done.length > 0 && (running || needed > 0 || t.status === "failed") && (
        <p className="text-muted text-xs">{pagesText(t.pages_done.length)} done so far.</p>
      )}
      {start.isError && !confirming && (
        <p role="alert" className="text-danger text-sm">
          {start.error.message}
        </p>
      )}
      {confirming && (
        <TranscribeDialog
          material={material}
          pages={t.pages_needed}
          busy={start.isPending}
          error={start.isError ? start.error.message : null}
          onConfirm={() => start.mutate(undefined, { onSuccess: () => setConfirming(false) })}
          onClose={() => {
            start.reset();
            setConfirming(false);
          }}
        />
      )}
    </section>
  );
}

/** The consent step: the page count, a thumbnail of each page to be sent, and where they go. */
export function TranscribeDialog({
  material,
  pages,
  busy,
  error,
  onConfirm,
  onClose,
}: {
  material: Material;
  pages: number[];
  busy: boolean;
  error: string | null;
  onConfirm: () => void;
  onClose: () => void;
}) {
  const count = pagesText(pages.length);
  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Transcribe {count}?</DialogTitle>
          <DialogDescription>
            {count} of {material.title} will be sent to AI:
          </DialogDescription>
        </DialogHeader>
        <Thumbnails material={material} pages={pages} />
        <p className="text-sm">{TRANSCRIBE_CONSENT}</p>
        {error && (
          <p role="alert" className="text-danger text-sm">
            {error}
          </p>
        )}
        <DialogFooter>
          <Button type="button" variant="outline" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button type="button" onClick={onConfirm} disabled={busy}>
            {busy ? "Starting…" : `Transcribe ${count}`}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

const THUMB_WIDTH = 112;

function Thumbnails({ material, pages }: { material: Material; pages: number[] }) {
  const isPdf = material.content_type === "application/pdf";
  const [doc, setDoc] = useState<PdfDocument | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!isPdf) return;
    let current: PdfDocument | null = null;
    let closed = false;
    openPdf(materialFileUrl(material.id)).then(
      (opened) => {
        if (closed) return opened.destroy();
        current = opened;
        setDoc(opened);
      },
      () => !closed && setFailed(true),
    );
    return () => {
      closed = true;
      current?.destroy();
    };
  }, [isPdf, material.id]);

  return (
    <ul
      aria-label="Pages to send"
      className="flex max-h-[45vh] flex-wrap gap-3 overflow-y-auto py-1"
    >
      {pages.map((page) => (
        <li key={page} className="grid justify-items-center gap-1">
          <div
            className="border-line bg-subtle grid min-h-36 place-items-center overflow-hidden rounded-md border"
            style={{ width: THUMB_WIDTH }}
          >
            {!isPdf ? (
              <img
                src={materialFileUrl(material.id)}
                alt={`Page ${page}`}
                className="block w-full"
              />
            ) : doc ? (
              <Thumb doc={doc} page={page} />
            ) : (
              <span className="text-muted p-2 text-center text-xs">
                {failed ? "Can't show this page" : "Loading…"}
              </span>
            )}
          </div>
          <span className="tabular text-muted text-xs">Page {page}</span>
        </li>
      ))}
    </ul>
  );
}

function Thumb({ doc, page }: { doc: PdfDocument; page: number }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!canvas.current) return;
    const task = doc.render(page, canvas.current, { width: THUMB_WIDTH });
    task.promise.catch((err: unknown) => {
      if (!(err instanceof PdfRenderCancelled)) setFailed(true);
    });
    return () => task.cancel();
  }, [doc, page]);

  if (failed)
    return <span className="text-muted p-2 text-center text-xs">Can't show this page</span>;
  return <canvas ref={canvas} role="img" aria-label={`Page ${page}`} className="block" />;
}
