import { X } from "lucide-react";
import { Link } from "react-router";
import type { Presentation } from "../api/contracts";
import { ProposalChanges } from "../proposals/ProposalChanges";
import { href } from "../router/routes";
import { Badge } from "../ui/badge";
import { Button } from "../ui/button";
import { DecisionButtons } from "./DecisionButtons";
import { PropertyChoice } from "./PropertyChoice";
import type { QueueItem, WorkspaceProposal } from "./reviewContracts";
import { citedSources, NOT_PENDING, originLabel, proposerLine, whenText } from "./reviewFormat";
import { QUEUE_FAILED } from "./useReviewQueue";

type Decision = "approved" | "rejected";

function Details({ proposal, workspaceError, names, titles, presentation, onRetry }: {
  readonly proposal: WorkspaceProposal | null;
  readonly workspaceError: string;
  readonly names: Readonly<Record<string, string>>;
  readonly titles: Readonly<Record<string, string>>;
  readonly presentation: Presentation | null;
  readonly onRetry: () => void;
}) {
  if (workspaceError) {
    return (
      <div className="flex flex-col items-start gap-2">
        <p role="alert" className="text-sm text-destructive">{workspaceError}</p>
        <Button variant="outline" size="sm" onClick={onRetry}>Retry</Button>
      </div>
    );
  }
  if (proposal === null) return <p role="status" className="text-sm text-muted-foreground">Loading details…</p>;
  const origin = originLabel(proposal.origin);
  const typeChange = proposal.changes?.type_change ?? null;
  const reason = typeof typeChange?.reason === "string" ? typeChange.reason : "";
  const sources = citedSources(proposal);
  return (
    <div className="flex flex-col gap-4 text-sm">
      {origin && <p className="text-muted-foreground">{origin}</p>}
      {proposal.source_date && <p className="text-muted-foreground">{`Source date: ${proposal.source_date}`}</p>}
      <ProposalChanges changes={proposal.changes} citation={proposal.citation} status={proposal.status}
        presentation={presentation} names={names} />
      {proposal.property_change && (
        <PropertyChoice change={proposal.property_change} selection={proposal.property_selection} />
      )}
      {typeChange && (
        <div className="flex flex-col items-start gap-1">
          <p>{`Why: ${reason}`}</p>
          <Link className="text-primary underline-offset-4 hover:underline" to={href("schema", { tab: "types" })}>
            Open Schema
          </Link>
        </div>
      )}
      {sources.length > 0 && (
        <div className="flex flex-col gap-1">
          <h3 className="text-xs font-medium text-muted-foreground">Sources cited</h3>
          <ul className="flex flex-col gap-1">
            {sources.map(id => {
              const title = titles[id] ?? id;
              return (
                <li key={id}>
                  <Link className="text-primary underline-offset-4 hover:underline" aria-label={`Open source document ${title}`}
                    to={href("source", { evidenceId: id })}>{title}</Link>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}

export function ReviewDrawer({ item, lookup, proposal, workspaceError, names, titles, presentation, onClose, onRetry,
  onDecided, onRefused }: {
  readonly item: QueueItem | null;
  readonly lookup: "loading" | "found" | "missing" | "error";
  readonly proposal: WorkspaceProposal | null;
  readonly workspaceError: string;
  readonly names: Readonly<Record<string, string>>;
  readonly titles: Readonly<Record<string, string>>;
  readonly presentation: Presentation | null;
  readonly onClose: () => void;
  readonly onRetry: () => void;
  readonly onDecided: (id: string, decision: Decision) => void;
  readonly onRefused?: (() => void) | undefined;
}) {
  const message = lookup === "loading" ? "Loading proposal…" : lookup === "missing" ? NOT_PENDING
    : lookup === "error" ? QUEUE_FAILED : "";
  return (
    <aside aria-label="Proposal details" className="flex flex-col gap-4 rounded-lg border border-border bg-card p-4">
      <div className="flex items-start justify-between gap-2">
        {item && lookup === "found" ? (
          <div className="flex flex-col gap-1">
            <h2 className="text-lg font-semibold">{item.title}</h2>
            {item.kind === "type_change" && <Badge variant="secondary" className="w-fit">Type change</Badge>}
          </div>
        ) : <span />}
        <Button variant="ghost" size="icon" aria-label="Close proposal details" onClick={onClose}>
          <X aria-hidden="true" />
        </Button>
      </div>
      {item && lookup === "found" ? (
        <>
          <div className="flex flex-col gap-1 text-sm text-muted-foreground">
            <p>{proposerLine(item)}</p>
            <p>{`Proposed ${whenText(item.created_at)}`}</p>
          </div>
          <Details proposal={proposal} workspaceError={workspaceError} names={names} titles={titles}
            presentation={presentation} onRetry={onRetry} />
          <DecisionButtons key={item.id} item={item} onDecided={decision => onDecided(item.id, decision)}
            onRefused={onRefused} />
        </>
      ) : (
        <p role={lookup === "error" ? "alert" : "status"} className="text-sm text-muted-foreground">{message}</p>
      )}
    </aside>
  );
}
