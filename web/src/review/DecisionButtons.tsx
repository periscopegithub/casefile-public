import { useState } from "react";
import { toast } from "sonner";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { Button } from "../ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "../ui/tooltip";
import type { QueueItem } from "./reviewContracts";

type Decision = "approved" | "rejected";

const DONE: Readonly<Record<Decision, string>> = { approved: "Proposal approved", rejected: "Proposal rejected" };

export function DecisionButtons({ item, onDecided, onRefused }: {
  readonly item: QueueItem;
  readonly onDecided: (decision: Decision) => void;
  readonly onRefused?: (() => void) | undefined;
}) {
  const api = useApi();
  const [busy, setBusy] = useState<Decision | null>(null);
  const [error, setError] = useState("");

  if (!item.can_approve) {
    return (
      <Tooltip>
        <TooltipTrigger render={<Button aria-disabled="true" className="cursor-not-allowed opacity-50"
          onClick={event => event.preventDefault()} />}>
          Approve
        </TooltipTrigger>
        <TooltipContent>{item.reason ?? ""}</TooltipContent>
      </Tooltip>
    );
  }

  const decide = (decision: Decision) => {
    if (busy) return;
    setBusy(decision);
    setError("");
    api.post(`proposals/${encodeURIComponent(item.id)}/review`, { json: { decision } }).json()
      .then(() => {
        setBusy(null);
        toast.success(DONE[decision]);
        onDecided(decision);
      })
      .catch(async (cause: unknown) => {
        setError(await errorMessage(cause));
        setBusy(null);
        onRefused?.();
      });
  };

  return (
    <div className="flex flex-col gap-2">
      <div className="flex gap-2">
        <Button type="button" variant="outline" disabled={busy !== null} onClick={() => decide("rejected")}>
          {busy === "rejected" ? "Rejecting…" : "Reject"}
        </Button>
        <Button type="button" disabled={busy !== null} onClick={() => decide("approved")}>
          {busy === "approved" ? "Approving…" : "Approve"}
        </Button>
      </div>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    </div>
  );
}
