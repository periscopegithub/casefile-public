import { useEffect, useId, useMemo, useRef } from "react";
import { useChanges } from "../api/useChanges";
import { useViewContext } from "../copilot/viewContext";
import { useLoad } from "../data/useLoad";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { filterHypotheses, HYPOTHESIS_STATUSES, hypothesesWorkspaceSchema, STATUS_LABELS } from "./hypothesesContracts";
import type { HypothesisFilter } from "./hypothesesContracts";
import { HypothesisCard } from "./HypothesisCard";
import { useHypothesesUrl } from "./hypothesesUrl";
import { hypothesesView } from "./hypothesesView";

const LOAD_FAILED = "Unable to load hypotheses. Check your connection and try again.";
const MAX_QUERY = 200;
const isStatus = (value: string): value is HypothesisFilter["status"] =>
  value === "all" || (HYPOTHESIS_STATUSES as readonly string[]).includes(value);

export function HypothesesPage() {
  const [filter, setUrl] = useHypothesesUrl();
  const statusId = useId();
  const loaded = useLoad("workspace", hypothesesWorkspaceSchema, LOAD_FAILED);
  const { reload } = loaded;
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const schedule = useRef(() => {
    if (timer.current !== null) clearTimeout(timer.current);
    timer.current = setTimeout(() => { timer.current = null; reload(); }, 300);
  });
  useEffect(() => () => { if (timer.current !== null) clearTimeout(timer.current); }, []);
  useChanges({
    onChange: entry => { if (entry.topics.includes("workspace")) schedule.current(); },
    onRestart: () => schedule.current(),
  });
  useViewContext(useMemo(() => hypothesesView(filter.q), [filter.q]));

  const workspace = loaded.value;
  const titles = useMemo(() => new Map((workspace?.evidence ?? []).map(item => [item.id, item.title])), [workspace]);
  const shown = useMemo(() => filterHypotheses(workspace?.hypotheses ?? [], filter), [workspace, filter]);

  const search = (value: string) => { setUrl({ q: value || null }, { history: "replace" }); };
  const chooseStatus = (value: string) => {
    if (isStatus(value)) setUrl({ status: value === "all" ? null : value });
  };

  return (
    <section className="flex flex-col gap-6">
      <header className="flex flex-col gap-1">
        <h1 className="text-xl font-semibold">Hypotheses</h1>
        <p className="text-sm text-muted-foreground">
          Each hypothesis lists the source documents that support or contradict it.
        </p>
      </header>
      <div className="flex items-end gap-4">
        <div className="w-[420px]">
          <Input type="search" aria-label="Search hypotheses" placeholder="Search titles and statements…"
            maxLength={MAX_QUERY} value={filter.q} onChange={event => search(event.target.value)} className="bg-card" />
        </div>
        <div className="flex w-[200px] flex-col gap-1.5">
          <label htmlFor={statusId} className="text-sm font-medium">Status</label>
          <select id={statusId} className={SELECT_CLASS} value={filter.status}
            onChange={event => chooseStatus(event.target.value)}>
            <option value="all">All</option>
            {HYPOTHESIS_STATUSES.map(status => <option key={status} value={status}>{STATUS_LABELS[status]}</option>)}
          </select>
        </div>
      </div>
      {loaded.status === "error" ? (
        <div className="flex items-center gap-3">
          <p role="alert" className="text-sm text-destructive">{loaded.error}</p>
          <Button type="button" variant="outline" size="sm" onClick={reload}>Retry</Button>
        </div>
      ) : !workspace ? (
        <p role="status" className="text-sm text-muted-foreground">Loading hypotheses…</p>
      ) : !workspace.hypotheses.length ? (
        <p className="text-sm text-muted-foreground">No hypotheses yet.</p>
      ) : !shown.length ? (
        <p className="text-sm text-muted-foreground">No hypotheses match this search.</p>
      ) : (
        <div className="flex flex-col gap-4">
          {shown.map(item => <HypothesisCard key={item.id} hypothesis={item} titles={titles} />)}
        </div>
      )}
    </section>
  );
}
