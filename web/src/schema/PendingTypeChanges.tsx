import { useCallback, useEffect, useState } from "react";
import { z } from "zod";
import { useApi } from "../api/session";
import { useChanges } from "../api/useChanges";
import { failureMessage, isAbort } from "../entities/entityRequests";
import { DecisionButtons } from "../review/DecisionButtons";
import { reviewQueueSchema } from "../review/reviewContracts";
import type { QueueItem } from "../review/reviewContracts";
import { typeChangeSchema } from "../typeContracts";
import type { TypeChange, TypeRegistry } from "../typeContracts";
import { Button } from "../ui/button";
import { TypeChangeDiff } from "./TypeChangeDiff";

export const QUEUE_PAGE = 100;
export const QUEUE_PAGES = 50;
export const PENDING_FAILED = "Unable to load pending type changes. Check your connection and try again.";

const workspaceChangesSchema = z.object({
  proposals: z.array(z.object({
    id: z.string(),
    proposed_by: z.string(),
    changes: z.object({ type_change: typeChangeSchema.nullable().default(null) }).passthrough().nullable().default(null),
  }).passthrough()).default([]),
});

type Pending = { readonly item: QueueItem; readonly change: TypeChange; readonly proposedBy: string };
type Loaded<T> = { readonly status: "loading" | "ready" | "error"; readonly value: T | null; readonly error: string };

const LOADING = { status: "loading", value: null, error: "" } as const;

function useAsync<T>(load: (signal: AbortSignal) => Promise<T>): Loaded<T> & { readonly reload: () => void } {
  const [state, setState] = useState<Loaded<T>>(LOADING);
  const [generation, setGeneration] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal)
      .then(value => { if (!controller.signal.aborted) setState({ status: "ready", value, error: "" }); })
      .catch(async (cause: unknown) => {
        if (controller.signal.aborted || isAbort(cause)) return;
        const error = await failureMessage(cause, PENDING_FAILED);
        if (!controller.signal.aborted) setState({ status: "error", value: null, error });
      });
    return () => controller.abort();
  }, [load, generation]);
  const reload = useCallback(() => setGeneration(value => value + 1), []);
  return { ...state, reload };
}

export function PendingTypeChanges({ registry }: { readonly registry: TypeRegistry | null }) {
  const api = useApi();
  const readQueue = useCallback(async (signal: AbortSignal) => {
    const items: QueueItem[] = [];
    let offset: number | null = null;
    for (let page = 0; page < QUEUE_PAGES; page += 1) {
      const search = offset === null ? `tab=all&limit=${QUEUE_PAGE}` : `tab=all&limit=${QUEUE_PAGE}&offset=${offset}`;
      const raw: unknown = await api.get(`review/queue?${search}`, { signal }).json();
      const parsed = reviewQueueSchema.parse(raw);
      items.push(...parsed.items.filter(item => item.kind === "type_change"));
      offset = parsed.next_offset;
      if (offset === null) break;
    }
    return items;
  }, [api]);
  const readWorkspace = useCallback(async (signal: AbortSignal) => {
    const raw: unknown = await api.get("workspace", { signal }).json();
    return workspaceChangesSchema.parse(raw);
  }, [api]);
  const queue = useAsync(readQueue);
  const workspace = useAsync(readWorkspace);
  const reloadQueue = queue.reload, reloadWorkspace = workspace.reload;
  const reloadAll = useCallback(() => { reloadQueue(); reloadWorkspace(); }, [reloadQueue, reloadWorkspace]);
  useChanges({ onChange: entry => { if (entry.topics.includes("workspace")) reloadAll(); }, onRestart: reloadAll });

  const failed = queue.status === "error" ? queue.error : workspace.status === "error" ? workspace.error : "";
  if (failed) {
    return (
      <div role="alert" className="flex items-center gap-3 text-sm text-destructive">
        <p>{failed}</p>
        <Button type="button" variant="outline" size="sm" onClick={reloadAll}>Retry</Button>
      </div>
    );
  }
  const proposals = new Map((workspace.value?.proposals ?? []).map(proposal => [proposal.id, proposal]));
  const pending: Pending[] = (queue.value ?? []).flatMap(item => {
    const proposal = proposals.get(item.id);
    const change = proposal?.changes?.type_change;
    return proposal && change ? [{ item, change, proposedBy: proposal.proposed_by }] : [];
  });
  if (!pending.length) return null;
  return (
    <section className="flex flex-col gap-3" aria-label="Pending type changes">
      <h2 className="text-lg font-semibold">Pending type changes ({pending.length})</h2>
      {pending.map(({ item, change, proposedBy }) => (
        <article key={item.id} aria-label={`Type change ${item.title}`}
          className="flex flex-col gap-3 rounded-lg border border-border bg-card p-4">
          <div className="flex flex-col gap-0.5">
            <h3 className="text-base font-semibold">{item.title}</h3>
            <p className="text-xs text-muted-foreground">Proposed by {item.proposer.staff_id} · {item.proposer.team_label}</p>
          </div>
          <TypeChangeDiff change={change} registry={registry} proposedBy={proposedBy} pending />
          <DecisionButtons item={item} onDecided={reloadAll} onRefused={reloadQueue} />
        </article>
      ))}
    </section>
  );
}
