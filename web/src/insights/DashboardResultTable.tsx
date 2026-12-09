import { Button } from "../ui/button";
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "../ui/table";
import type { DashboardPanel } from "./dashboardContracts";
import { fullGroupLabel } from "./dashboardChart";
import type { SummaryGroup } from "./summaryContracts";
import { summaryGroupId } from "./summaryHelpers";

const CELL = "whitespace-normal align-top";

export function DashboardResultTable({ groups, panel, onSources }: {
  readonly groups: readonly SummaryGroup[]; readonly panel: Exclude<DashboardPanel, { kind: "graph_link" }>;
  readonly onSources: (ids: readonly string[]) => void;
}) {
  return (
    <div role="region" aria-label="Dashboard summary table" tabIndex={0} className="rounded-md border border-border">
      <Table>
        <TableCaption className="mt-0 mb-2 caption-top text-left">
          {panel.kind === "summary_bar" ? `Chart data table · ${panel.measure}` : "Published summary table"}
        </TableCaption>
        <TableHeader>
          <TableRow>
            <TableHead scope="col">Typed group</TableHead>
            <TableHead scope="col">Measures and sources</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {groups.map(group => {
            const measures = panel.kind === "summary_bar" ? group.measures.filter(item => item.name === panel.measure)
              : group.measures;
            const contributions = panel.kind === "summary_bar" ? measures[0]?.source_ids ?? [] : group.source_ids;
            return (
              <TableRow key={summaryGroupId(group)} className="cursor-pointer" onClick={event => {
                if (event.target instanceof Element && event.target.closest("button")) return;
                onSources(contributions);
              }}>
                <TableCell className={CELL}>
                  <Button type="button" variant="link" className="h-auto justify-start p-0 text-left whitespace-normal"
                    onClick={() => onSources(contributions)}>{fullGroupLabel(group)}</Button>
                  <p className="mt-1 text-xs text-muted-foreground">{`${group.input_rows} input rows`}</p>
                </TableCell>
                <TableCell className={CELL}>
                  <dl className="flex flex-col gap-2">
                    {measures.map(measure => (
                      <div key={measure.name} className="flex flex-col gap-1">
                        <dt className="text-muted-foreground">{`${measure.name} · ${measure.op}`}</dt>
                        <dd className="flex flex-col gap-1">
                          <code className="font-mono text-xs break-all">
                            {measure.value === null ? "No numeric values" : String(measure.value)}
                          </code>
                          <p className="text-xs text-muted-foreground">
                            {`Missing excluded: ${measure.missing_count} · null excluded: ${measure.null_count}`}
                          </p>
                          <div>
                            <Button type="button" variant="outline" size="sm" onClick={() => onSources(measure.source_ids)}>
                              {`Inspect ${measure.name} contributions (${measure.source_ids.length})`}
                            </Button>
                          </div>
                        </dd>
                      </div>
                    ))}
                  </dl>
                  <div className="mt-2">
                    <Button type="button" variant="outline" size="sm" onClick={() => onSources(group.source_ids)}>
                      {`Inspect all ${group.source_ids.length} group rows`}
                    </Button>
                  </div>
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}
