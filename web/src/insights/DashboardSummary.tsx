import { useState } from "react";
import { cn } from "../lib/utils";
import { Button } from "../ui/button";
import type { DashboardPanel } from "./dashboardContracts";
import { boundedRatios, chartGroups, decimalSign, fullGroupLabel } from "./dashboardChart";
import { DashboardResultTable } from "./DashboardResultTable";
import type { SummaryRun, SummaryVersion } from "./summaryContracts";
import { summaryGroupId } from "./summaryHelpers";
import { SummarySources } from "./SummarySources";

const PAGE_SIZE = 25;
const BAR: Readonly<Record<ReturnType<typeof decimalSign>, string>> = {
  positive: "bg-primary", negative: "bg-destructive", zero: "bg-muted-foreground", empty: "bg-transparent",
};

export function DashboardSummary({ panel, run, definition }: {
  readonly panel: DashboardPanel; readonly run: SummaryRun; readonly definition: SummaryVersion;
}) {
  const [page, setPage] = useState(0);
  const [sources, setSources] = useState<readonly string[] | null>(null);
  if (panel.kind === "graph_link" || run.status !== "published" || !run.result) return null;
  const groups = panel.kind === "summary_bar" ? chartGroups(run.result.groups, panel, definition) : run.result.groups;
  const pages = Math.max(1, Math.ceil(groups.length / PAGE_SIZE));
  const current = Math.min(page, pages - 1);
  const visible = groups.slice(current * PAGE_SIZE, (current + 1) * PAGE_SIZE);
  const values = groups.map(group => {
    const measure = group.measures.find(item => panel.kind === "summary_bar" && item.name === panel.measure);
    return measure?.value === null || measure?.value === undefined ? null : String(measure.value);
  });
  const ratios = boundedRatios(values);
  const selectedMeasure = definition.measures.find(item => panel.kind === "summary_bar" && item.name === panel.measure);
  const units = selectedMeasure?.op === "sum"
    ? `${selectedMeasure.property.toLowerCase().endsWith("_minor") ? "Minor units" : "Source units"} (${selectedMeasure.property}) · no unit or currency conversion`
    : "Count of input rows";
  return (
    <section aria-label="Published dashboard result" className="flex flex-col gap-3 text-sm">
      <p className="text-muted-foreground">
        Calculated summary, not original evidence or a verified finding. Pinned run <code className="font-mono text-xs">{run.id}</code>
        {` · definition v${run.definition_version} · input ${run.input_revision_id}.`}
      </p>
      <p>{`Published at: ${run.reviewed_at ?? "Not recorded"}`}</p>
      {panel.kind === "summary_bar" && <>
        <p>{`Measure: ${panel.measure} · ${panel.currency === null ? "Non-monetary" : `Currency: ${panel.currency}`} · bars compare absolute magnitude across all matching groups.`}</p>
        <p>{`Units: ${units}.`}</p>
      </>}
      <p>{`${groups.length} groups · ${run.result.input_rows} input rows. Missing and null values are excluded from sums.`}</p>
      {!groups.length && <p>No groups for this selection.</p>}
      {panel.kind === "summary_bar" && (
        <ol className="flex flex-col gap-3" start={current * PAGE_SIZE + 1}>
          {visible.map((group, index) => {
            const offset = current * PAGE_SIZE + index;
            const value = values[offset] ?? null;
            const sign = decimalSign(value);
            const measure = group.measures.find(item => item.name === panel.measure);
            return (
              <li key={summaryGroupId(group)} className="flex flex-col gap-1">
                <button type="button" onClick={() => setSources(measure?.source_ids ?? [])}
                  className="flex flex-col gap-1 rounded-md border border-border p-2 text-left hover:bg-muted/50">
                  <span>{fullGroupLabel(group)}</span>
                  <span>
                    <code className="font-mono text-xs break-all">{value ?? "No numeric values"}</code>
                    {sign !== "empty" && <span>{` · ${sign}`}</span>}
                  </span>
                  <span className="block h-2 w-full rounded-sm bg-muted" aria-hidden="true">
                    <span className={cn("block h-2 rounded-sm", BAR[sign])}
                      style={{ width: `${(ratios[offset] ?? 0) * 50}%` }} />
                  </span>
                  <span className="text-xs text-muted-foreground">Inspect contributions</span>
                </button>
                <p className="text-xs text-muted-foreground">
                  {`Missing excluded: ${measure?.missing_count ?? 0} · null excluded: ${measure?.null_count ?? 0}`}
                </p>
                <div className="flex flex-wrap gap-2">
                  <Button type="button" variant="outline" size="sm" onClick={() => setSources(measure?.source_ids ?? [])}>
                    {`Inspect ${panel.measure} contributions (${measure?.source_ids.length ?? 0})`}
                  </Button>
                  <Button type="button" variant="outline" size="sm" onClick={() => setSources(group.source_ids)}>
                    {`Inspect all ${group.source_ids.length} group rows`}
                  </Button>
                </div>
              </li>
            );
          })}
        </ol>
      )}
      {!!visible.length && <DashboardResultTable groups={visible} panel={panel} onSources={setSources} />}
      <nav aria-label="Dashboard group pages" className="flex items-center gap-3">
        <Button type="button" variant="outline" size="sm" disabled={current === 0}
          onClick={() => { setPage(current - 1); setSources(null); }}>Previous groups</Button>
        <span role="status" className="text-muted-foreground">{`Page ${current + 1} of ${pages} · 25 groups per page`}</span>
        <Button type="button" variant="outline" size="sm" disabled={current + 1 >= pages}
          onClick={() => { setPage(current + 1); setSources(null); }}>Next groups</Button>
      </nav>
      {sources && <>
        <div><Button type="button" variant="outline" size="sm" onClick={() => setSources(null)}>Close source rows</Button></div>
        <SummarySources rows={run.source_rows} sourceIds={sources} />
      </>}
    </section>
  );
}
