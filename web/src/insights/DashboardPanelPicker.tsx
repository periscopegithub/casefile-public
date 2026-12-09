import { useEffect, useId, useState } from "react";
import { z } from "zod";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { isAbort } from "../entities/entityRequests";
import { graphViewSchema } from "../graphContracts";
import type { GraphView } from "../graphContracts";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { Label } from "../ui/label";
import { chartCurrencies, currencyProperty } from "./dashboardChart";
import type { DashboardPanel } from "./dashboardContracts";
import { loadSummaries, loadSummary } from "./summaryApi";
import type { Summary, SummaryRun, SummaryVersion } from "./summaryContracts";

const viewsSchema = z.array(graphViewSchema);
const FIELD = "flex flex-col gap-1.5";

export function DashboardPanelPicker({ onAdd, onCancel, replacement }: {
  readonly onAdd: (panel: DashboardPanel) => void; readonly onCancel: () => void;
  readonly replacement: DashboardPanel | null;
}) {
  const api = useApi();
  const id = useId();
  const [kind, setKind] = useState<DashboardPanel["kind"]>(replacement?.kind ?? "summary_table");
  const [title, setTitle] = useState(replacement?.title ?? "");
  const [summaries, setSummaries] = useState<readonly Summary[]>([]);
  const [views, setViews] = useState<readonly GraphView[]>([]);
  const [summaryId, setSummaryId] = useState("");
  const [runId, setRunId] = useState("");
  const [runs, setRuns] = useState<readonly SummaryRun[]>([]);
  const [versions, setVersions] = useState<readonly SummaryVersion[]>([]);
  const [measureName, setMeasureName] = useState("");
  const [currency, setCurrency] = useState<string | null>(null);
  const [graphSource, setGraphSource] = useState("");
  const [loading, setLoading] = useState(true);
  const [loadingRuns, setLoadingRuns] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    void Promise.all([
      loadSummaries(api, controller.signal),
      api.get("graph/views", { signal: controller.signal }).json(),
    ]).then(([items, rawViews]) => {
      if (controller.signal.aborted) return;
      setSummaries(items);
      setViews(viewsSchema.parse(rawViews));
    }).catch(async (cause: unknown) => {
      if (controller.signal.aborted || isAbort(cause)) return;
      const message = await errorMessage(cause);
      if (!controller.signal.aborted) setError(message);
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [api]);

  useEffect(() => {
    if (!summaryId) { setLoadingRuns(false); return; }
    const controller = new AbortController();
    setLoadingRuns(true);
    setError("");
    void loadSummary(api, summaryId, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setRuns(result.runs.filter(run => run.status === "published" && run.result));
      setVersions(result.versions);
    }).catch(async (cause: unknown) => {
      if (controller.signal.aborted || isAbort(cause)) return;
      const message = await errorMessage(cause);
      if (!controller.signal.aborted) setError(message);
    }).finally(() => { if (!controller.signal.aborted) setLoadingRuns(false); });
    return () => controller.abort();
  }, [api, summaryId]);

  const run = runs.find(item => item.id === runId);
  const definition = versions.find(item => item.version === run?.definition_version);
  const measure = definition?.measures.find(item => item.name === measureName);
  const property = measure ? currencyProperty(measure, definition?.group_by) : null;
  const currencies = property ? chartCurrencies(run?.result?.groups ?? [], property) : [];
  const graph = views.find(view => view.id === graphSource)?.state ?? null;
  const valid = !!title.trim() && !loading && !loadingRuns && (kind === "graph_link" ? !!graph?.nodes.length
    : !!run && !!definition && (kind === "summary_table"
      || (!!measure && (!property || (currency !== null && currencies.includes(currency))))));

  function add() {
    if (!valid) return;
    const base = { id: replacement?.id ?? crypto.randomUUID(), title: title.trim() };
    switch (kind) {
      case "graph_link": if (graph) onAdd({ ...base, kind, state: structuredClone(graph) }); return;
      case "summary_table": if (run) onAdd({ ...base, kind, summary_id: summaryId, run_id: run.id }); return;
      case "summary_bar":
        if (run && measure) {
          onAdd({ ...base, kind, summary_id: summaryId, run_id: run.id, measure: measure.name,
            currency: property ? currency : null });
        }
        return;
    }
  }

  return (
    <fieldset className="flex flex-col gap-3 rounded-md border border-border p-3">
      <legend className="px-1 text-sm font-semibold">{replacement ? "Replace pinned panel reference" : "Add dashboard panel"}</legend>
      <div className={FIELD}>
        <Label htmlFor={`${id}-title`}>Panel title</Label>
        <Input id={`${id}-title`} value={title} maxLength={120} onChange={event => setTitle(event.target.value)} />
      </div>
      <div className={FIELD}>
        <Label htmlFor={`${id}-kind`}>Panel kind</Label>
        <select id={`${id}-kind`} className={SELECT_CLASS} value={kind} onChange={event => {
          const next = event.target.value;
          if (next === "summary_table" || next === "summary_bar" || next === "graph_link") setKind(next);
        }}>
          <option value="summary_table">Summary table</option>
          <option value="summary_bar">Summary bar chart</option>
          <option value="graph_link">Graph link</option>
        </select>
      </div>
      {loading && <p role="status" className="text-sm text-muted-foreground">Loading authorized panel sources…</p>}
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      {kind === "graph_link" ? <>
        <div className={FIELD}>
          <Label htmlFor={`${id}-graph`}>Capture graph from</Label>
          <select id={`${id}-graph`} className={SELECT_CLASS} value={graphSource}
            onChange={event => setGraphSource(event.target.value)}>
            <option value="">Choose one of your saved graph views</option>
            {views.map(view => <option key={view.id} value={view.id}>{`${view.name} · v${view.version}`}</option>)}
          </select>
        </div>
        <p className="text-sm text-muted-foreground">A copy of this layout is captured. Later changes to your saved view do not
          alter the dashboard.</p>
      </> : <>
        <div className={FIELD}>
          <Label htmlFor={`${id}-summary`}>Summary</Label>
          <select id={`${id}-summary`} className={SELECT_CLASS} value={summaryId} onChange={event => {
            setSummaryId(event.target.value);
            setRunId("");
            setRuns([]);
            setVersions([]);
            setMeasureName("");
            setCurrency(null);
          }}>
            <option value="">Choose a summary</option>
            {summaries.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </div>
        <div className={FIELD}>
          <Label htmlFor={`${id}-run`}>Published run to pin</Label>
          <select id={`${id}-run`} className={SELECT_CLASS} value={runId} disabled={!summaryId || loadingRuns}
            onChange={event => { setRunId(event.target.value); setMeasureName(""); setCurrency(null); }}>
            <option value="">Choose an exact published run</option>
            {runs.map(item => (
              <option key={item.id} value={item.id}>
                {`${item.created_at} · definition v${item.definition_version} · ${item.id}`}
              </option>
            ))}
          </select>
        </div>
        {loadingRuns && <p role="status" className="text-sm text-muted-foreground">Loading published runs…</p>}
        {summaryId && !loadingRuns && !runs.length
          && <p className="text-sm text-muted-foreground">No published results for this summary.</p>}
        {kind === "summary_bar" && <>
          <div className={FIELD}>
            <Label htmlFor={`${id}-measure`}>Measure</Label>
            <select id={`${id}-measure`} className={SELECT_CLASS} value={measureName}
              onChange={event => { setMeasureName(event.target.value); setCurrency(null); }}>
              <option value="">Choose one measure</option>
              {definition?.measures.map(item => (
                <option key={item.name} value={item.name}>{`${item.name} · ${item.op}`}</option>
              ))}
            </select>
          </div>
          {property && (
            <div className={FIELD}>
              <Label htmlFor={`${id}-currency`}>Currency</Label>
              <select id={`${id}-currency`} className={SELECT_CLASS} value={currency === null ? "" : JSON.stringify(currency)}
                onChange={event => {
                  const choice = currencies.find(item => JSON.stringify(item) === event.target.value);
                  setCurrency(choice ?? null);
                }}>
                <option value="">Choose one currency</option>
                {currencies.map(item => <option key={item} value={JSON.stringify(item)}>{JSON.stringify(item)}</option>)}
              </select>
            </div>
          )}
        </>}
      </>}
      <div className="flex flex-wrap gap-2">
        <Button type="button" disabled={!valid} onClick={add}>
          {replacement ? "Replace with selected reference" : "Add selected panel"}
        </Button>
        <Button type="button" variant="outline" onClick={onCancel}>Cancel panel selection</Button>
      </div>
    </fieldset>
  );
}
