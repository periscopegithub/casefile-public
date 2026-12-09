import { useId, useState } from "react";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { Button } from "../ui/button";
import { Label } from "../ui/label";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ui/table";
import type { SummaryGroup, SummaryRun } from "./summaryContracts";
import { compareSummaryGroups, summaryGroupId, summaryKeyLabel } from "./summaryHelpers";
import { SummarySources } from "./SummarySources";

const CELL = "whitespace-normal align-top";
const PAIRS = "grid grid-cols-[minmax(0,auto)_minmax(0,1fr)] gap-x-3 gap-y-1";

function GroupLabel({ group }: { readonly group: SummaryGroup }) {
  return group.keys.length ? (
    <dl className={PAIRS}>
      {group.keys.map(key => (
        <div key={key.property} className="contents">
          <dt className="text-muted-foreground">{key.property}</dt>
          <dd className="min-w-0 break-all"><code className="font-mono text-xs">{summaryKeyLabel(key)}</code></dd>
        </div>
      ))}
    </dl>
  ) : <span>All input rows (no grouping)</span>;
}

function MeasureValues({ group }: { readonly group: SummaryGroup | null }) {
  return group ? (
    <dl className="flex flex-col gap-2">
      {group.measures.map(measure => (
        <div key={measure.name} className="flex flex-col gap-0.5">
          <dt className="text-muted-foreground">{measure.name} · {measure.op}</dt>
          <dd className="flex flex-col gap-0.5">
            <code className="font-mono text-xs break-all">{measure.value === null ? "No numeric values" : measure.value}</code>
            <p className="text-xs text-muted-foreground">Missing excluded: {measure.missing_count} · null excluded: {measure.null_count}</p>
          </dd>
        </div>
      ))}
    </dl>
  ) : <span>Group absent</span>;
}

export function SummaryComparisonTable({ before, after }: {
  readonly before: readonly SummaryGroup[]; readonly after: readonly SummaryGroup[];
}) {
  const comparison = compareSummaryGroups(before, after);
  return <>
    <p className="text-muted-foreground">Groups match by typed keys. Absent means absent from this input, not deletion of
      evidence. Values remain exact decimal strings.</p>
    <div role="region" aria-label="Historical summary comparison" tabIndex={0} className="rounded-md border border-border">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead scope="col">Group and change</TableHead>
            <TableHead scope="col">Earlier result</TableHead>
            <TableHead scope="col">This result</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {comparison.map(item => (
            <TableRow key={item.id}>
              <TableCell className={CELL}>
                {item.after ? <GroupLabel group={item.after} /> : item.before && <GroupLabel group={item.before} />}
                <p className="mt-1 text-xs text-muted-foreground">{item.status}</p>
              </TableCell>
              <TableCell className={CELL}><MeasureValues group={item.before} /></TableCell>
              <TableCell className={CELL}><MeasureValues group={item.after} /></TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  </>;
}

export function SummaryResults({ run, runs }: { readonly run: SummaryRun; readonly runs: readonly SummaryRun[] }) {
  const id = useId();
  const [sources, setSources] = useState<readonly string[] | null>(null);
  const [comparisonId, setComparisonId] = useState("");
  const compatible = runs.filter(item => item.id !== run.id && item.definition_version === run.definition_version
    && item.dataset_id === run.dataset_id && item.result);
  const comparison = compatible.find(item => item.id === comparisonId);
  if (!run.result) return null;
  return (
    <section aria-label="Summary results" className="flex flex-col gap-3 text-sm">
      <h4 className="font-semibold">Calculated summary · {run.result.input_rows} input rows · {run.result.groups.length} groups</h4>
      <p className="text-muted-foreground">This is a calculated table, not original evidence or a verified investigative
        finding. It uses the selected revision's published mapped rows, not cumulative object history or current display
        choices.</p>
      <p className="text-muted-foreground">Counts include all rows. Sums exclude missing and null values; their excluded
        counts are shown separately.</p>
      {!run.result.groups.length && <p>No groups in this result.</p>}
      {!!run.result.groups.length && (
        <div role="region" aria-label="Summary result table" tabIndex={0} className="rounded-md border border-border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead scope="col">Typed group</TableHead>
                <TableHead scope="col">Measures</TableHead>
                <TableHead scope="col">Source rows</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {run.result.groups.map(group => (
                <TableRow key={summaryGroupId(group)}>
                  <TableCell className={CELL}>
                    <GroupLabel group={group} />
                    <p className="mt-1 text-xs text-muted-foreground">{group.input_rows} input {group.input_rows === 1 ? "row" : "rows"}</p>
                  </TableCell>
                  <TableCell className={CELL}><MeasureValues group={group} /></TableCell>
                  <TableCell className={CELL}>
                    <div className="flex flex-wrap gap-2">
                      <Button type="button" variant="outline" size="sm" onClick={() => setSources(group.source_ids)}>
                        {`Inspect all ${group.source_ids.length} group ${group.source_ids.length === 1 ? "row" : "rows"}`}
                      </Button>
                      {group.measures.map(measure => (
                        <Button key={measure.name} type="button" variant="outline" size="sm"
                          onClick={() => setSources(measure.source_ids)}>
                          {`Inspect ${measure.name} contributions (${measure.source_ids.length})`}
                        </Button>
                      ))}
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      {sources && <>
        <div><Button type="button" variant="outline" size="sm" onClick={() => setSources(null)}>Close source rows</Button></div>
        <SummarySources rows={run.source_rows} sourceIds={sources} />
      </>}
      <details className="rounded-md border border-border p-3">
        <summary className="cursor-pointer font-medium">Compare historical results</summary>
        <div className="mt-2 flex flex-col gap-3">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={`${id}-compare`}>Earlier run (same definition version)</Label>
            <select id={`${id}-compare`} className={SELECT_CLASS} value={comparisonId}
              onChange={event => setComparisonId(event.target.value)}>
              <option value="">Select a run to compare</option>
              {compatible.map(item => (
                <option key={item.id} value={item.id}>{`${item.created_at} · ${item.status} · input ${item.input_revision_id} · ${item.id}`}</option>
              ))}
            </select>
          </div>
          {!compatible.length && <p className="text-muted-foreground">No other results for this definition version.</p>}
          {comparison?.result && <SummaryComparisonTable before={comparison.result.groups} after={run.result.groups} />}
        </div>
      </details>
    </section>
  );
}
