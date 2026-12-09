import { useMemo, useState } from "react";
import { useViewContext } from "../copilot/viewContext";
import type { ViewSnapshot } from "../copilot/viewContextContract";
import { useLoad } from "../data/useLoad";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { orgChartSchema } from "./adminContracts";
import type { TeamView } from "./adminContracts";
import { adminPaths } from "./adminRequests";
import { LOADING_ORG, NO_TEAMS_MATCH, ORG_LOAD_FAILED } from "./adminText";
import { flattenTree, visibleRows } from "./orgTree";
import { OrgTreeRow } from "./OrgTreeRow";
import { RemoveTeamDialog } from "./RemoveTeamDialog";
import { TeamFormDialog } from "./TeamFormDialog";

type OpenDialog = { readonly kind: "add"; readonly parent: TeamView } | { readonly kind: "edit"; readonly team: TeamView }
  | { readonly kind: "remove"; readonly team: TeamView };

export function OrgChart() {
  const chart = useLoad(adminPaths.org, orgChartSchema, ORG_LOAD_FAILED);
  const [filter, setFilter] = useState("");
  const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(() => new Set());
  const [selected, setSelected] = useState<string | null>(null);
  const [dialog, setDialog] = useState<OpenDialog | null>(null);
  const root = chart.value?.root ?? null;
  const rows = useMemo(() => root ? flattenTree(root) : [], [root]);
  const shown = useMemo(() => visibleRows(rows, collapsed, filter), [rows, collapsed, filter]);
  const filtering = filter.trim() !== "";
  const snapshot = useMemo<ViewSnapshot>(() => ({ view: "admin.org", title: "Org chart", focus_id: selected }),
    [selected]);
  useViewContext(snapshot);

  const toggle = (teamId: string) => setCollapsed(previous => {
    const next = new Set(previous);
    if (next.has(teamId)) next.delete(teamId); else next.add(teamId);
    return next;
  });
  const saved = () => { setDialog(null); chart.reload(); };

  return (
    <section className="flex flex-col gap-4">
      <h1 className="font-heading text-2xl font-semibold text-foreground">Org chart</h1>
      <Input aria-label="Filter Teams" placeholder="Filter Teams" value={filter} className="max-w-sm"
        onChange={event => setFilter(event.target.value)} />
      {chart.status === "error" && (
        <div className="flex items-center gap-3">
          <p role="alert" className="text-sm text-destructive">{chart.error}</p>
          <Button type="button" variant="outline" size="sm" onClick={chart.reload}>Retry</Button>
        </div>
      )}
      {root === null && chart.status !== "error" && (
        <p role="status" className="text-sm text-muted-foreground">{LOADING_ORG}</p>
      )}
      {root !== null && (
        <div className="flex flex-col gap-2 rounded-xl border border-border bg-card p-3">
          <div role="tree" aria-label="Org chart" className="flex flex-col gap-0.5">
            {shown.map(row => (
              <OrgTreeRow key={row.team.id} row={row} isRoot={row.team.id === root.id}
                expanded={filtering || !collapsed.has(row.team.id)} selected={selected === row.team.id}
                onToggle={() => toggle(row.team.id)} onSelect={() => setSelected(row.team.id)}
                onAdd={parent => setDialog({ kind: "add", parent })} onEdit={team => setDialog({ kind: "edit", team })}
                onRemove={team => setDialog({ kind: "remove", team })} />
            ))}
          </div>
          {shown.length === 0 && <p className="text-sm text-muted-foreground">{NO_TEAMS_MATCH}</p>}
        </div>
      )}
      {root !== null && dialog !== null && dialog.kind !== "remove" && (
        <TeamFormDialog mode={dialog} root={root} onClose={() => setDialog(null)} onSaved={saved} />
      )}
      {dialog?.kind === "remove" && (
        <RemoveTeamDialog team={dialog.team} onClose={() => setDialog(null)} onRemoved={saved} />
      )}
    </section>
  );
}
