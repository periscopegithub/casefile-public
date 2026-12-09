import { useMemo, useState } from "react";
import { Button } from "../ui/button";
import type { ReviewWorkspace } from "./reviewContracts";
import { whenText } from "./reviewFormat";
import { WorkspaceState } from "./TasksTab";

const LOG_PAGE = 50;

export function ActivityLogTab({ workspace, error, onRetry }: {
  readonly workspace: ReviewWorkspace | null;
  readonly error: string;
  readonly onRetry: () => void;
}) {
  const [shown, setShown] = useState(LOG_PAGE);
  const events = useMemo(() => [...(workspace?.audit ?? [])].reverse(), [workspace]);
  if (workspace === null) return <WorkspaceState error={error} onRetry={onRetry} />;
  if (events.length === 0) return <p className="text-sm text-muted-foreground">No activity yet.</p>;
  return (
    <div className="flex flex-col gap-3">
      <ol aria-label="Activity log" className="flex flex-col gap-2">
        {events.slice(0, shown).map(event => (
          <li key={event.id} className="flex items-baseline gap-3 text-sm">
            <span className="font-mono">{event.operation}</span>
            <span>{event.actor}</span>
            <span className="text-xs text-muted-foreground">{whenText(event.created_at)}</span>
          </li>
        ))}
      </ol>
      {shown < events.length && (
        <Button variant="outline" className="w-full" onClick={() => setShown(value => value + LOG_PAGE)}>
          Show older activity
        </Button>
      )}
    </div>
  );
}
