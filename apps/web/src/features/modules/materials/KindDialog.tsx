import { useId, useState } from "react";

import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import { Label } from "@/ui/label";
import { NativeSelect } from "@/ui/native-select";

import { usePaper, useUpdateMaterial, type Material } from "./api";
import { KIND_LABELS, KINDS, type MaterialKind } from "./kinds";

const questions = (count: number) => (count === 1 ? "1 past question" : `${count} past questions`);

/** Change what a material is. Leaving past paper drops its details and, after a confirmation,
 * its past questions. */
export function KindDialog({
  material,
  moduleId,
  onClose,
}: {
  material: Material;
  moduleId: string;
  onClose: () => void;
}) {
  const id = useId();
  const update = useUpdateMaterial(moduleId);
  const isPaper = material.kind === "past_paper";
  const paper = usePaper(material.id, isPaper);
  const [kind, setKind] = useState<MaterialKind>(material.kind);
  const [confirming, setConfirming] = useState(false);
  const leaving = isPaper && kind !== "past_paper";
  const count = paper.data?.question_count ?? 0;

  async function change() {
    await update.mutateAsync({ id: material.id, changes: { kind } });
    onClose();
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Change kind</DialogTitle>
          <DialogDescription>{material.title}</DialogDescription>
        </DialogHeader>
        <form
          className="grid gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            if (kind === material.kind) return onClose();
            if (leaving && count > 0) return setConfirming(true);
            void change().catch(() => undefined);
          }}
        >
          <div className="grid gap-1">
            <Label htmlFor={`${id}-kind`}>Kind</Label>
            <NativeSelect
              id={`${id}-kind`}
              value={kind}
              onChange={(event) => setKind(event.target.value as MaterialKind)}
            >
              {KINDS.map((k) => (
                <option key={k} value={k}>
                  {KIND_LABELS[k]}
                </option>
              ))}
            </NativeSelect>
          </div>
          {leaving && (
            <p className="text-muted text-sm">
              Its paper details (year, sitting, left-out pages) are removed.
            </p>
          )}
          {update.isError && (
            <p role="alert" className="text-danger text-sm">
              {update.error.message}
            </p>
          )}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={update.isPending}>
              Cancel
            </Button>
            <Button type="submit" disabled={update.isPending || (leaving && paper.isPending)}>
              {update.isPending ? "Saving…" : "Save"}
            </Button>
          </DialogFooter>
        </form>
        <ConfirmDialog
          open={confirming}
          onOpenChange={setConfirming}
          title={`Change ${material.title} to ${KIND_LABELS[kind]}?`}
          description={`This removes ${questions(count)}.`}
          confirmLabel="Change kind"
          busyLabel="Saving…"
          onConfirm={change}
        />
      </DialogContent>
    </Dialog>
  );
}
