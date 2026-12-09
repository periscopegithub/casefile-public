import { Badge } from "../ui/badge";
import { Button } from "../ui/button";
import { cn } from "../lib/utils";
import type { QueueItem } from "./reviewContracts";
import { proposerLine, whenText } from "./reviewFormat";
import type { QueueTab } from "./reviewUrl";

const EMPTY: Readonly<Record<QueueTab, string>> = {
  awaiting: "Nothing is waiting for your approval.",
  mine: "You have no pending proposals.",
  all: "No pending proposals you can see.",
};

export function QueueList({ tab, items, status, error, more, paging, openId, onOpen, onLoadMore, onRetry }: {
  readonly tab: QueueTab;
  readonly items: readonly QueueItem[];
  readonly status: "idle" | "loading" | "ready" | "error";
  readonly error: string;
  readonly more: boolean;
  readonly paging: boolean;
  readonly openId: string;
  readonly onOpen: (id: string) => void;
  readonly onLoadMore: () => void;
  readonly onRetry: () => void;
}) {
  if (status === "error") {
    return (
      <div className="flex flex-col items-start gap-3">
        <p role="alert" className="text-sm text-destructive">{error}</p>
        <Button variant="outline" onClick={onRetry}>Retry</Button>
      </div>
    );
  }
  if (status !== "ready") return <p role="status" className="text-sm text-muted-foreground">Loading proposals…</p>;
  if (items.length === 0) return <p className="text-sm text-muted-foreground">{EMPTY[tab]}</p>;
  return (
    <div className="flex flex-col gap-3">
      <ul aria-label="Proposals" className="flex flex-col gap-2">
        {items.map(item => (
          <li key={item.id} data-proposal-id={item.id} data-can-approve={String(item.can_approve)}>
            <button type="button" aria-label={`Open proposal ${item.title}`} aria-pressed={item.id === openId}
              onClick={() => onOpen(item.id)}
              className={cn("flex w-full flex-col items-start gap-1 rounded-md border border-border px-4 py-3 text-left hover:bg-muted/50",
                item.id === openId && "border-primary bg-muted/50")}>
              <span className="flex items-center gap-2">
                <span className="font-medium">{item.title}</span>
                {item.kind === "type_change" && <Badge variant="secondary">Type change</Badge>}
              </span>
              <span className="text-xs text-muted-foreground">{proposerLine(item)}</span>
              <span className="text-xs text-muted-foreground">{whenText(item.created_at)}</span>
            </button>
          </li>
        ))}
      </ul>
      {more && (
        <Button variant="outline" className="w-full" disabled={paging} onClick={onLoadMore}>
          {paging ? "Loading more proposals…" : "Load more proposals"}
        </Button>
      )}
    </div>
  );
}
