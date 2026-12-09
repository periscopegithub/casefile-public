import { useState } from "react";
import { toast } from "sonner";
import { useApi } from "../api/session";
import { Button } from "../ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "../ui/dialog";
import type { TeamView } from "./adminContracts";
import { adminFailure, removeTeam } from "./adminRequests";
import { removeTeamText, removedTeamToast } from "./adminText";

export function RemoveTeamDialog({ team, onClose, onRemoved }: {
  readonly team: TeamView; readonly onClose: () => void; readonly onRemoved: (view: TeamView) => void;
}) {
  const api = useApi();
  const [busy, setBusy] = useState(false);
  const [refusal, setRefusal] = useState("");

  async function remove() {
    if (busy) return;
    setBusy(true); setRefusal("");
    try {
      const view = await removeTeam(api, team.id, team.version);
      toast.success(removedTeamToast(team.label));
      onRemoved(view);
    } catch (cause: unknown) {
      setRefusal((await adminFailure(cause)).message);
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={next => { if (!next && !busy) onClose(); }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Remove Team</DialogTitle>
          <DialogDescription>{removeTeamText(team.label)}</DialogDescription>
        </DialogHeader>
        {refusal && <p role="alert" className="text-sm text-destructive">{refusal}</p>}
        <DialogFooter>
          <Button type="button" variant="outline" disabled={busy} onClick={onClose}>Cancel</Button>
          <Button type="button" variant="destructive" disabled={busy} onClick={() => { void remove(); }}>
            Remove Team
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
