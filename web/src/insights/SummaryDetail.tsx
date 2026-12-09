import { useCallback, useContext, useEffect, useId, useRef, useState } from "react";
import { z } from "zod";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { useChanges } from "../api/useChanges";
import { mappingVersionSchema, revisionSchema } from "../data/datasetContracts";
import type { Dataset, DatasetRevision } from "../data/datasetContracts";
import { whenText } from "../data/dataFormat";
import { DatasetPicker } from "../data/DatasetPicker";
import type { CurrentVersion } from "../data/useCurrentVersion";
import { ValueText } from "../data/ValueText";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { Button } from "../ui/button";
import { Label } from "../ui/label";
import { useInsightsUrl } from "./insightsUrl";
import { InsightsRequestScope } from "./requestScope";
import { loadSummary, summaryPath } from "./summaryApi";
import type { Summary, SummaryRun, SummaryVersion } from "./summaryContracts";
import { SummaryDefinitionEditor } from "./SummaryDefinitionEditor";
import { summaryRunTarget } from "./summaryHelpers";
import { SummaryPreviewForm } from "./SummaryPreviewForm";
import { SummaryRunView } from "./SummaryRunView";

const POLL_MS = 1500;
const RELOAD_DELAY_MS = 500;
const revisionsSchema = z.array(revisionSchema);
const mappingsSchema = z.array(mappingVersionSchema);

const newestFirst = (a: SummaryRun, b: SummaryRun) => b.created_at.localeCompare(a.created_at);

export function SummaryDetail({ summary, datasets, currentVersion }: {
  readonly summary: Summary; readonly datasets: readonly Dataset[]; readonly currentVersion: CurrentVersion;
}) {
  const api = useApi();
  const id = useId();
  const [url, setUrl] = useInsightsUrl();
  const { locked } = useContext(InsightsRequestScope);
  const [versions, setVersions] = useState<readonly SummaryVersion[]>([]);
  const [runs, setRuns] = useState<readonly SummaryRun[]>([]);
  const [revisions, setRevisions] = useState<readonly DatasetRevision[]>([]);
  const [properties, setProperties] = useState<readonly string[]>([]);
  const [versionNumber, setVersionNumber] = useState("");
  const [prepared, setPrepared] = useState<SummaryRun | null>(null);
  const [preparation, setPreparation] = useState(0);
  const [loading, setLoading] = useState(true);
  const [inputsLoading, setInputsLoading] = useState(false);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const path = summaryPath(summary.id);
  const previewTarget = useRef<HTMLElement | null>(null);
  const generation = useRef(0);
  const focused = useRef("");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const version = currentVersion.version;
  const newest = [...versions].sort((a, b) => b.version - a.version)[0];
  const datasetId = url.dataset || newest?.dataset_id || "";

  const schedule = useCallback(() => {
    if (timer.current !== null) clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      timer.current = null;
      setReload(value => value + 1);
    }, RELOAD_DELAY_MS);
  }, []);
  useEffect(() => () => { if (timer.current !== null) clearTimeout(timer.current); }, []);
  useChanges({ onChange: entry => {
    if (entry.topics.includes("workspace") || entry.topics.includes("jobs")) schedule();
  }, onRestart: schedule });

  useEffect(() => {
    const controller = new AbortController();
    const initial = generation.current;
    setLoading(true);
    setError("");
    void loadSummary(api, summary.id, controller.signal).then(detail => {
      if (controller.signal.aborted) return;
      if (initial === generation.current) {
        setVersions(detail.versions);
        setRuns(detail.runs);
      }
    }).catch(async (cause: unknown) => {
      const message = await errorMessage(cause);
      if (!controller.signal.aborted) setError(message);
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [api, summary.id, reload, version]);

  useEffect(() => {
    if (!datasetId) {
      setRevisions([]);
      setProperties([]);
      return;
    }
    const controller = new AbortController();
    const base = `datasets/${encodeURIComponent(datasetId)}`;
    setInputsLoading(true);
    void Promise.all([
      api.get(`${base}/revisions`, { signal: controller.signal }).json().then(raw => revisionsSchema.parse(raw)),
      api.get(`${base}/mappings`, { signal: controller.signal }).json().then(raw => mappingsSchema.parse(raw)),
    ]).then(([inputs, mappings]) => {
      if (controller.signal.aborted) return;
      setRevisions(inputs.filter(item => item.status === "approved"));
      setProperties([...new Set(mappings.flatMap(item => Object.values(item.properties)))]);
    }).catch(async (cause: unknown) => {
      const message = await errorMessage(cause);
      if (!controller.signal.aborted) setError(message);
    }).finally(() => { if (!controller.signal.aborted) setInputsLoading(false); });
    return () => controller.abort();
  }, [api, datasetId, reload, version]);

  const visibleRuns = runs.filter(item => item.dataset_id === datasetId).sort(newestFirst);
  const visibleVersions = versions.filter(item => item.dataset_id === datasetId).sort((a, b) => a.version - b.version);
  const selected = visibleVersions.find(item => String(item.version) === versionNumber) ?? visibleVersions.at(-1) ?? null;
  const active = visibleRuns.some(run => run.status === "queued" || run.status === "running");

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    let pending = false;
    const interval = setInterval(() => {
      if (pending) return;
      pending = true;
      const current = generation.current;
      void loadSummary(api, summary.id, controller.signal).then(detail => {
        if (!controller.signal.aborted && generation.current === current) {
          setRuns(detail.runs);
          setVersions(detail.versions);
          setError("");
        }
      }).catch(async (cause: unknown) => {
        const message = await errorMessage(cause);
        if (!controller.signal.aborted) setError(message);
      }).finally(() => { pending = false; });
    }, POLL_MS);
    return () => { controller.abort(); clearInterval(interval); };
  }, [api, summary.id, active]);

  useEffect(() => {
    if (!url.run || loading || focused.current === url.run) return;
    const target = document.getElementById(summaryRunTarget(url.run));
    if (!target) return;
    target.focus();
    target.scrollIntoView({ block: "start" });
    focused.current = url.run;
  }, [url.run, loading, runs, datasetId]);

  const updated = (run: SummaryRun) => {
    generation.current += 1;
    setRuns(current => [...current.filter(item => item.id !== run.id), run]);
    if (run.status === "published" || run.status === "rejected") currentVersion.reload();
  };

  return (
    <section aria-label={`Summary ${summary.name}`} className="flex flex-col gap-6 rounded-lg border border-border bg-card p-6">
      <div className="flex items-start justify-between gap-4">
        <div className="flex flex-col gap-1">
          <h2 className="text-lg font-semibold">{summary.name}</h2>
          <p className="text-sm text-muted-foreground">Results keep their sources; an eligible approver publishes each one.</p>
          <p className="font-mono text-xs text-muted-foreground">Summary ID {summary.id} · created by {summary.created_by}</p>
        </div>
        <Button type="button" variant="outline" disabled={locked} onClick={() => {
          setReload(value => value + 1);
          currentVersion.reload();
        }}>Refresh summary</Button>
      </div>
      <div className="max-w-md">
        <DatasetPicker datasets={datasets} value={datasetId} onChange={next => {
          setVersionNumber("");
          setPrepared(null);
          setUrl({ dataset: next || null });
        }} />
      </div>
      {(loading || inputsLoading) && <p role="status" className="text-sm text-muted-foreground">Loading definition versions,
        approved inputs and runs…</p>}
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      {currentVersion.error && <p role="alert" className="text-sm text-destructive">{currentVersion.error}</p>}
      {!loading && !datasetId && <p className="text-sm text-muted-foreground">Choose the dataset this summary counts.</p>}
      {datasetId && <>
        {!!visibleVersions.length && (
          <div className="flex max-w-md flex-col gap-1.5">
            <Label htmlFor={`${id}-version`}>Saved definition version</Label>
            <select id={`${id}-version`} className={SELECT_CLASS} value={selected?.version ?? ""} disabled={locked}
              onChange={event => {
                setVersionNumber(event.target.value);
                setPrepared(null);
                setPreparation(value => value + 1);
              }}>
              {visibleVersions.map(item => (
                <option key={item.version} value={item.version}>{`Version ${item.version} · ${whenText(item.created_at)}`}</option>
              ))}
            </select>
          </div>
        )}
        {selected && (
          <details className="rounded-md border border-border p-3 text-sm">
            <summary className="cursor-pointer font-medium">Saved definition v{selected.version} · immutable</summary>
            <div className="mt-2">
              <ValueText value={{ dataset_id: selected.dataset_id, group_by: selected.group_by, measures: selected.measures }} />
            </div>
          </details>
        )}
        <SummaryDefinitionEditor key={selected?.version ?? "new"} path={path} datasetId={datasetId} properties={properties}
          version={selected} loading={loading || inputsLoading} onSaved={saved => {
            generation.current += 1;
            setVersions(current => [...current.filter(item => item.version !== saved.version), saved]);
            setVersionNumber(String(saved.version));
            setPrepared(null);
          }} />
        <section ref={previewTarget} tabIndex={-1} aria-label="Prepare summary run" className="outline-none">
          {selected && (
            <SummaryPreviewForm key={`${selected.version}-${preparation}`} path={path} version={selected} revisions={revisions}
              currentVersion={version} prepared={prepared} onQueued={updated} />
          )}
        </section>
        {!loading && !visibleRuns.length && <p className="text-sm text-muted-foreground">No summary runs for this dataset
          yet.</p>}
        {visibleRuns.map(run => (
          <SummaryRunView key={`${run.id}-${run.status}-${run.result_sha256 ?? ""}`} run={run} runs={visibleRuns}
            revisions={revisions} currentVersion={version} summaryId={summary.id} onUpdated={updated} onPrepare={item => {
              setVersionNumber(String(item.definition_version));
              setPrepared(item);
              setPreparation(value => value + 1);
              previewTarget.current?.focus();
              previewTarget.current?.scrollIntoView({ block: "start" });
            }} onLink={item => setUrl({ run: item.id }, { history: "replace" })} />
        ))}
      </>}
    </section>
  );
}
