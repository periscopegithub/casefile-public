import { useState } from "react";
import type { ReactNode } from "react";
import { toast } from "sonner";
import { useApi } from "../api/session";
import { Button } from "../ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "../ui/dialog";
import { isNoChange, previewSummary } from "./accessSelection";
import type { ReplicateMode, ReplicatePreview, SourceItem, TeamAccessView } from "./adminContracts";
import { adminFailure, setAccess } from "./adminRequests";
import {
  ACCESS_UPDATED, NO_CHANGES, NOTHING_BESIDES_OWN, REPLICATE_CHILDREN_TEXT, REPLICATE_PARENT_TEXT,
} from "./adminText";

function Column({ name, items, mark }: {
  readonly name: "Was" | "Now"; readonly items: readonly SourceItem[]; readonly mark: (item: SourceItem) => ReactNode;
}) {
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <h3 className="text-sm font-medium">{name}</h3>
      <ul aria-label={name} className="flex flex-col gap-1 text-sm">
        {items.length
          ? items.map(item => <li key={item.id}>{mark(item)}</li>)
          : <li className="text-muted-foreground">{NOTHING_BESIDES_OWN}</li>}
      </ul>
    </div>
  );
}

export function ReplicateDialog({ teamId, mode, preview, onClose, onConfirmed, onConflict }: {
  readonly teamId: string; readonly mode: ReplicateMode; readonly preview: ReplicatePreview;
  readonly onClose: () => void; readonly onConfirmed: (view: TeamAccessView) => void; readonly onConflict: () => void;
}) {
  const api = useApi();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const removed = new Set(preview.removed.map(item => item.id));
  const added = new Set(preview.added.map(item => item.id));
  const unchanged = isNoChange(preview);

  const confirm = async () => {
    setBusy(true);
    setProblem("");
    try {
      const view = await setAccess(api, teamId, {
        expected_access_version: preview.access_version, source_ids: preview.now.map(item => item.id),
      });
      toast.success(ACCESS_UPDATED);
      onConfirmed(view);
    } catch (cause: unknown) {
      const failure = await adminFailure(cause);
      if (failure.status === 409) {
        onClose();
        onConflict();
        return;
      }
      setProblem(failure.message);
      setBusy(false);
    }
  };

  return (
    <Dialog open onOpenChange={next => { if (!next && !busy) onClose(); }}>
      <DialogContent showCloseButton={false} style={{ maxWidth: "40rem" }}>
        <DialogHeader>
          <DialogTitle>Review access change</DialogTitle>
          <DialogDescription>{mode === "parent" ? REPLICATE_PARENT_TEXT : REPLICATE_CHILDREN_TEXT}</DialogDescription>
        </DialogHeader>
        {unchanged
          ? <p role="status" className="text-sm text-muted-foreground">{NO_CHANGES}</p>
          : <>
            <p className="text-sm">{previewSummary(preview)}</p>
            <div className="grid grid-cols-2 gap-4">
              <Column name="Was" items={preview.was} mark={item => removed.has(item.id)
                ? <del className="text-destructive">{item.label}</del> : <>{item.label}</>} />
              <Column name="Now" items={preview.now} mark={item => <>
                {item.label}
                {added.has(item.id) && <span className="ml-2 text-emerald-400">+ added</span>}
              </>} />
            </div>
            {problem && <p role="alert" className="text-sm text-destructive">{problem}</p>}
          </>}
        <DialogFooter>
          {unchanged
            ? <Button type="button" variant="outline" onClick={onClose}>Close</Button>
            : <>
              <Button type="button" variant="outline" disabled={busy} onClick={onClose}>Cancel</Button>
              <Button type="button" disabled={busy} onClick={() => void confirm()}>{busy ? "Saving…" : "Confirm"}</Button>
            </>}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
