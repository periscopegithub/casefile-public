import { Link } from "react-router";
import { href } from "../router/routes";
import type { DashboardPanel, ResolvedPanel } from "./dashboardContracts";
import { DashboardSummary } from "./DashboardSummary";

const MAX_SEEDS = 10;

export function DashboardPanelView({ panel, resolved }: { readonly panel: DashboardPanel; readonly resolved: ResolvedPanel }) {
  return (
    <article aria-label={`Dashboard panel ${panel.title}`}
      className="flex min-w-0 flex-col gap-3 rounded-lg border border-border bg-card p-4">
      <h3 className="text-base font-semibold">{panel.title}</h3>
      {resolved.newer_run_id && (
        <p className="rounded-md border border-border bg-muted/30 p-2 text-sm">A newer published result is available. This
          panel still uses its pinned run. Edit the dashboard to replace it explicitly.</p>
      )}
      {panel.kind === "graph_link" ? <GraphPanel ids={(resolved.graph?.nodes ?? []).map(node => node.id)} />
        : resolved.run && resolved.definition
          && <DashboardSummary panel={panel} run={resolved.run} definition={resolved.definition} />}
    </article>
  );
}

function GraphPanel({ ids }: { readonly ids: readonly string[] }) {
  if (!ids.length) return <p className="text-sm text-muted-foreground">No entities in this saved layout.</p>;
  return (
    <div className="flex flex-col gap-2 text-sm">
      <p>{`Saved graph layout · ${ids.length} entities. Opens the current records you can read, not a historical snapshot.`}</p>
      {ids.length > MAX_SEEDS && <p className="text-muted-foreground">{`The graph opens with the first 10 of ${ids.length} entities.`}</p>}
      <div>
        <Link to={href("graph", { seed: ids.slice(0, MAX_SEEDS) })}
          className="text-primary underline-offset-4 hover:underline">Open in Graph</Link>
      </div>
    </div>
  );
}
