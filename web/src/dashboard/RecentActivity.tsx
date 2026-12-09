import { History } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import { useApi } from "../api/session";
import { useChanges } from "../api/useChanges";
import { feedHistoryPageSchema } from "../changeContracts";
import type { FeedEntry } from "../changeContracts";
import { failureMessage, isAbort } from "../entities/entityRequests";
import { href } from "../router/routes";
import { Button } from "../ui/button";
import { activityLabel, HISTORY_PAGE, prependLive, recordSummary, topicLabels, withoutHistory } from "./activityFormat";
import type { ActivityRow } from "./activityFormat";

const ACTIVITY_FAILED = "Unable to load recent activity. Check your connection and try again.";
const RECORDS_SHOWN = 50;

function ActivityItem({ entry }: { readonly entry: FeedEntry }) {
  const summary = recordSummary(entry);
  const topics = topicLabels(entry);
  return (
    <li data-cause-kind={entry.cause.kind} data-cause-id={entry.cause.id ?? undefined} data-at={entry.at}
      className="flex gap-3 py-3">
      <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-primary/10 text-primary">
        <History className="size-4" aria-hidden="true" />
      </span>
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <p className="text-sm">
          <span className="font-medium">{entry.actor}</span> · <span>{activityLabel(entry)}</span>
        </p>
        {topics && <small className="text-xs text-muted-foreground">{topics}</small>}
        {summary && (
          <details className="text-sm">
            <summary className="cursor-pointer text-muted-foreground">{summary}</summary>
            <ul className="mt-1 flex flex-col gap-1 pl-4">
              {entry.records.slice(0, RECORDS_SHOWN).map(record => (
                <li key={`${record.kind}:${record.id}`} className="flex items-baseline gap-2">
                  {record.kind === "object" && record.operation !== "deleted"
                    ? <Link to={href("graph", { seed: [record.id] })} aria-label={`Show object ${record.id} on the graph`}
                      className="font-mono text-primary underline-offset-4 hover:underline">{record.id}</Link>
                    : <span className="font-mono">{record.id}</span>}
                  <small className="text-xs text-muted-foreground">{`${record.kind} ${record.operation}`}</small>
                </li>
              ))}
            </ul>
          </details>
        )}
        <time dateTime={entry.at} className="text-xs text-muted-foreground">{new Date(entry.at).toLocaleString()}</time>
      </div>
    </li>
  );
}

export function RecentActivity() {
  const api = useApi();
  const [live, setLive] = useState<readonly ActivityRow[]>([]);
  const [history, setHistory] = useState<readonly ActivityRow[]>([]);
  const [older, setOlder] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [paging, setPaging] = useState(false);
  const [error, setError] = useState("");
  const [request, setRequest] = useState(0);
  const nextKey = useRef(0);
  const scope = useRef<AbortController | null>(null);
  const keyed = useCallback((entries: readonly FeedEntry[]) =>
    entries.map(entry => ({ key: nextKey.current++, entry })), []);

  useChanges(useMemo(() => ({
    onChange: (entry: FeedEntry) => setLive(rows => prependLive(rows, { key: nextKey.current++, entry })),
    onRestart: () => { setLive([]); setRequest(value => value + 1); },
  }), []));

  useEffect(() => {
    const controller = new AbortController();
    scope.current = controller;
    setLoading(true);
    setPaging(false);
    setError("");
    api.get("changes", { searchParams: { before: "head", limit: HISTORY_PAGE }, signal: controller.signal }).json()
      .then(raw => {
        if (controller.signal.aborted) return;
        const page = feedHistoryPageSchema.parse(raw);
        setHistory(keyed(page.entries));
        setLive(rows => withoutHistory(rows, page.entries));
        setOlder(page.older);
        setLoading(false);
      })
      .catch(async (cause: unknown) => {
        if (controller.signal.aborted || isAbort(cause)) return;
        const message = await failureMessage(cause, ACTIVITY_FAILED);
        if (controller.signal.aborted) return;
        setHistory([]);
        setOlder(null);
        setError(message);
        setLoading(false);
      });
    return () => controller.abort();
  }, [api, keyed, request]);

  async function loadOlder() {
    const controller = scope.current;
    if (!controller || older === null) return;
    setPaging(true);
    setError("");
    try {
      const raw = await api.get("changes", { searchParams: { before: older, limit: HISTORY_PAGE },
        signal: controller.signal }).json();
      if (controller.signal.aborted) return;
      const page = feedHistoryPageSchema.parse(raw);
      setHistory(rows => [...rows, ...keyed(page.entries)]);
      setOlder(page.older);
    } catch (cause: unknown) {
      if (controller.signal.aborted || isAbort(cause)) return;
      const message = await failureMessage(cause, ACTIVITY_FAILED);
      if (!controller.signal.aborted) setError(message);
    } finally {
      if (!controller.signal.aborted) setPaging(false);
    }
  }

  const rows = [...live, ...history];
  return (
    <section aria-labelledby="recent-activity-title" className="flex flex-col gap-4">
      <h2 id="recent-activity-title" className="text-xl font-semibold">Recent activity</h2>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      {loading && rows.length === 0 && <p role="status" className="text-sm text-muted-foreground">Loading recent activity…</p>}
      {!loading && !error && rows.length === 0 && (
        <div className="flex flex-col gap-1 rounded-lg border border-border p-6 text-center">
          <h3 className="text-sm font-medium">No activity yet</h3>
          <p className="text-sm text-muted-foreground">Approved changes and new proposals appear here.</p>
        </div>
      )}
      {rows.length > 0 && (
        <ol aria-label="Recent activity entries" className="flex flex-col divide-y divide-border">
          {rows.map(({ key, entry }) => <ActivityItem key={key} entry={entry} />)}
        </ol>
      )}
      {!loading && older !== null && (
        <Button type="button" variant="outline" className="w-full" disabled={paging} onClick={() => { void loadOlder(); }}>
          {paging ? "Loading older activity…" : "Load older"}
        </Button>
      )}
    </section>
  );
}
