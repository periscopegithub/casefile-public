import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { z } from "zod";
import { useApi } from "../api/session";
import { useChanges } from "../api/useChanges";
import { datasetSchema } from "../data/datasetContracts";
import { useCurrentVersion } from "../data/useCurrentVersion";
import { useLoad } from "../data/useLoad";
import { failureMessage, isAbort } from "../entities/entityRequests";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { Label } from "../ui/label";
import { useInsightsUrl } from "./insightsUrl";
import { MutationStatus } from "./MutationStatus";
import { InsightsRequestScope } from "./requestScope";
import { loadSummaries, summaryPath } from "./summaryApi";
import { summarySchema } from "./summaryContracts";
import type { Summary } from "./summaryContracts";
import { SummaryDetail } from "./SummaryDetail";
import { useInsightsMutation } from "./useInsightsMutation";

export const SUMMARIES_FAILED = "Unable to load summaries. Check your connection and try again.";
const DATASETS_FAILED = "Unable to load datasets. Check your connection and try again.";
const RELOAD_DELAY_MS = 500;
const datasetsSchema = z.array(datasetSchema);

export function SummariesTab() {
  const api = useApi();
  const id = useId();
  const [url, setUrl] = useInsightsUrl();
  const current = useCurrentVersion();
  const datasets = useLoad("datasets", datasetsSchema, DATASETS_FAILED);
  const [summaries, setSummaries] = useState<readonly Summary[]>([]);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const [name, setName] = useState("");
  const [locks, setLocks] = useState<ReadonlySet<string>>(new Set());
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const setLock = useCallback((key: string, locked: boolean) => setLocks(present => {
    if (present.has(key) === locked) return present;
    const next = new Set(present);
    if (locked) next.add(key); else next.delete(key);
    return next;
  }), []);
  const mutation = useInsightsMutation(summarySchema, created => {
    setSummaries(present => [...present.filter(item => item.id !== created.id), created]);
    setName("");
    toast.success("Summary created");
    setUrl({ summary: created.id, run: null, dataset: null });
  });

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
    setError("");
    void loadSummaries(api, controller.signal).then(items => {
      if (controller.signal.aborted) return;
      setSummaries(items);
      setStatus("ready");
    }).catch(async (cause: unknown) => {
      if (controller.signal.aborted || isAbort(cause)) return;
      const message = await failureMessage(cause, SUMMARIES_FAILED);
      if (controller.signal.aborted) return;
      setError(message);
      setStatus("error");
    });
    return () => controller.abort();
  }, [api, reload]);

  const locked = mutation.locked || locks.size > 0;
  const scope = useMemo(() => ({ locked, setLock }), [locked, setLock]);
  const summary = url.summary ? summaries.find(item => item.id === url.summary) : summaries[0];
  const submit = () => {
    const trimmed = name.trim();
    if (trimmed && !locked) mutation.submit({ path: summaryPath(), payload: { name: trimmed } });
  };

  return (
    <InsightsRequestScope.Provider value={scope}>
      <div className="grid grid-cols-[280px_minmax(0,1fr)] gap-6">
        <div className="flex flex-col gap-4">
          <nav aria-label="Summaries" className="flex flex-col gap-1">
            <h2 className="text-sm font-semibold text-muted-foreground">Summaries</h2>
            {status === "loading" && <p role="status" className="text-sm text-muted-foreground">Loading summaries…</p>}
            {status === "error" && (
              <div role="alert" className="flex flex-col gap-2 text-sm text-destructive">
                <p>{error}</p>
                <div><Button type="button" variant="outline" size="sm" onClick={() => {
                  setStatus("loading");
                  setReload(value => value + 1);
                }}>Retry</Button></div>
              </div>
            )}
            {status === "ready" && !summaries.length && <p className="text-sm text-muted-foreground">No summaries yet. Create one,
              then save a definition for an approved dataset.</p>}
            {summaries.map(item => (
              <Button key={item.id} type="button" variant="ghost" aria-label={`Open summary ${item.name}`}
                aria-current={item.id === summary?.id ? "true" : undefined} disabled={locked}
                className="justify-start aria-[current=true]:bg-muted"
                onClick={() => setUrl({ summary: item.id, run: null, dataset: null })}>
                {item.name}
              </Button>
            ))}
          </nav>
          <form aria-label="New summary" className="flex flex-col gap-2 rounded-md border border-border p-3" onSubmit={event => {
            event.preventDefault();
            submit();
          }}>
            <h3 className="text-sm font-semibold">New summary</h3>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor={`${id}-name`}>Summary name</Label>
              <Input id={`${id}-name`} required maxLength={120} value={name} disabled={locked}
                onChange={event => setName(event.target.value)} />
            </div>
            <div><Button type="submit" disabled={locked || !name.trim()}>Create summary</Button></div>
            <MutationStatus {...mutation} />
          </form>
        </div>
        <div className="flex min-w-0 flex-col gap-4">
          {datasets.status === "error" && (
            <div role="alert" className="flex items-center gap-3 text-sm text-destructive">
              <p>{datasets.error}</p>
              <Button type="button" variant="outline" size="sm" onClick={datasets.reload}>Retry</Button>
            </div>
          )}
          {status === "ready" && url.summary && !summary && <p role="alert" className="text-sm text-destructive">There is no
            summary with this ID.</p>}
          {summary && (
            <SummaryDetail key={summary.id} summary={summary} datasets={datasets.value ?? []} currentVersion={current} />
          )}
        </div>
      </div>
    </InsightsRequestScope.Provider>
  );
}
