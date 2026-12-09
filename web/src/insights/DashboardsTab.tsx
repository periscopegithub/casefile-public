import { useEffect, useId, useState } from "react";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { isAbort } from "../entities/entityRequests";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { Button } from "../ui/button";
import { Label } from "../ui/label";
import { loadDashboard, loadDashboards, resolveDashboard } from "./dashboardApi";
import type { DashboardEntry, DashboardVersion, ResolvedPanel } from "./dashboardContracts";
import { DashboardEditor } from "./DashboardEditor";
import { DashboardPanelView } from "./DashboardPanelView";
import { useInsightsUrl } from "./insightsUrl";
import { UnsavedDashboardPrompt } from "./UnsavedDashboardPrompt";

type Loaded = {
  readonly version: DashboardVersion; readonly versions: readonly DashboardVersion[];
  readonly resolved: ReadonlyMap<string, ResolvedPanel>;
};
type Editor = { readonly version: DashboardVersion | null; readonly key: string };

export function DashboardsTab() {
  const api = useApi();
  const id = useId();
  const [url, setUrl] = useInsightsUrl();
  const [entries, setEntries] = useState<readonly DashboardEntry[]>([]);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [editor, setEditor] = useState<Editor | null>(null);
  const [pending, setPending] = useState<(() => void) | null>(null);
  const [reload, setReload] = useState(0);
  const [loadingCatalog, setLoadingCatalog] = useState(true);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const selected = url.dashboard;
  const requested = url.version;

  useEffect(() => {
    const controller = new AbortController();
    setEntries([]);
    setLoadingCatalog(true);
    setError("");
    void loadDashboards(api, controller.signal).then(items => {
      if (!controller.signal.aborted) setEntries(items);
    }).catch(async (cause: unknown) => {
      if (controller.signal.aborted || isAbort(cause)) return;
      const message = await errorMessage(cause);
      if (!controller.signal.aborted) setError(message);
    }).finally(() => { if (!controller.signal.aborted) setLoadingCatalog(false); });
    return () => controller.abort();
  }, [api, reload]);

  useEffect(() => {
    setLoaded(null);
    if (!selected) return;
    const controller = new AbortController();
    setLoading(true);
    setError("");
    void loadDashboard(api, { id: selected, version: requested }, controller.signal).then(async detail => {
      const resolved = await resolveDashboard(api, detail.version, controller.signal);
      if (!controller.signal.aborted) setLoaded({ ...detail, resolved });
    }).catch(async (cause: unknown) => {
      if (controller.signal.aborted || isAbort(cause)) return;
      const message = await errorMessage(cause);
      if (!controller.signal.aborted) setError(message);
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [api, selected, requested, reload]);

  function navigate(action: () => void) {
    if (editor) setPending(() => action); else action();
  }
  function choose(dashboard: string, version: number | null = null) {
    setEditor(null);
    setUrl({ dashboard: dashboard || null, version });
  }

  const latest = Math.max(loaded?.version.version ?? 0, ...entries.filter(item => item.id === selected).map(item => item.version),
    ...loaded?.versions.map(item => item.version) ?? []);
  const shown = loaded ? loaded.version.panels.flatMap(panel => {
    const resolved = loaded.resolved.get(panel.id);
    return resolved ? [{ panel, resolved }] : [];
  }) : [];

  return (
    <section aria-label="Shared dashboards" className="flex flex-col gap-6">
      <div className="flex flex-col gap-3">
        <p className="text-sm text-muted-foreground">Published calculations and captured graph views, pinned to immutable
          dashboard versions.</p>
        <div className="flex flex-wrap items-end gap-3">
          <div className="flex w-80 flex-col gap-1.5">
            <Label htmlFor={`${id}-dashboard`}>Dashboard</Label>
            <select id={`${id}-dashboard`} className={SELECT_CLASS} value={selected} onChange={event => {
              const next = event.target.value;
              navigate(() => choose(next));
            }}>
              <option value="">Choose a shared dashboard</option>
              {entries.map(item => <option key={item.id} value={item.id}>{`${item.title} · v${item.version}`}</option>)}
            </select>
          </div>
          <Button type="button" variant="outline" onClick={() => navigate(() => {
            setEditor(null);
            setReload(value => value + 1);
          })}>Refresh dashboards</Button>
          <Button type="button" onClick={() => navigate(() => setEditor({ version: null, key: crypto.randomUUID() }))}>
            New dashboard
          </Button>
        </div>
        {loadingCatalog && <p role="status" className="text-sm text-muted-foreground">Loading dashboards…</p>}
        {!loadingCatalog && !entries.length && <p className="text-sm text-muted-foreground">No shared dashboards yet.</p>}
      </div>
      <UnsavedDashboardPrompt open={pending !== null} onKeep={() => setPending(null)} onDiscard={() => {
        const action = pending;
        setPending(null);
        setEditor(null);
        action?.();
      }} />
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      {loading && <p role="status" className="text-sm text-muted-foreground">Loading dashboard and resolving saved references…</p>}
      {editor ? (
        <DashboardEditor key={editor.key} version={editor.version} resolved={loaded?.resolved ?? new Map()}
          onCancel={() => navigate(() => setEditor(null))} onSaved={version => {
            setEditor(null);
            setUrl({ dashboard: version.dashboard_id, version: null });
            setReload(value => value + 1);
          }} />
      ) : loaded && <>
        <div className="flex flex-col gap-3 rounded-lg border border-border bg-card p-4">
          <h2 className="text-lg font-semibold">{`${loaded.version.title} · version ${loaded.version.version}`}</h2>
          <p className="text-sm text-muted-foreground">{`Saved by ${loaded.version.created_by} · ${loaded.version.created_at}`}</p>
          <div className="flex flex-wrap items-end gap-3">
            <div className="flex w-96 flex-col gap-1.5">
              <Label htmlFor={`${id}-version`}>Version history</Label>
              <select id={`${id}-version`} className={SELECT_CLASS} value={loaded.version.version}
                onChange={event => choose(selected, Number(event.target.value))}>
                {loaded.versions.map(item => (
                  <option key={item.version} value={item.version}>
                    {`Version ${item.version} · ${item.created_at} · ${item.created_by}`}
                  </option>
                ))}
              </select>
            </div>
            <Button type="button" variant="outline" onClick={() => choose(selected)}>Load latest version</Button>
            <Button type="button" disabled={loaded.version.version !== latest}
              onClick={() => setEditor({ version: loaded.version, key: crypto.randomUUID() })}>Edit dashboard</Button>
          </div>
          {loaded.version.version !== latest
            && <p className="text-sm text-muted-foreground">Historical version. Load the latest version to edit.</p>}
          {!loaded.version.panels.length && <p className="text-sm text-muted-foreground">This dashboard has no panels.</p>}
        </div>
        <div className="grid grid-cols-2 gap-6">
          {shown.map(({ panel, resolved }) => (
            <DashboardPanelView key={`${loaded.version.dashboard_id}/${loaded.version.version}/${panel.id}`} panel={panel}
              resolved={resolved} />
          ))}
        </div>
      </>}
    </section>
  );
}
