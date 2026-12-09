import { useEffect, useState } from "react";
import { entitySearchSchema } from "../api/contracts";
import type { EntityHit, Presentation } from "../api/contracts";
import { useApi } from "../api/session";
import { failureMessage, isAbort } from "../entities/entityRequests";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import type { DraftObject } from "./proposalDraft";
import { FORM_FAILED, useDebounced } from "./useProposalData";

type Hits = { readonly q: string; readonly items: readonly EntityHit[]; readonly error: string };

export function EntityPicker({ label, objectTypes, value, presentation, onPick }: {
  readonly label: string;
  readonly objectTypes: readonly string[];
  readonly value: DraftObject | null;
  readonly presentation: Presentation | null;
  readonly onPick: (picked: DraftObject | null) => void;
}) {
  const api = useApi();
  const [query, setQuery] = useState("");
  const q = useDebounced(query).trim();
  const [hits, setHits] = useState<Hits | null>(null);
  const typeLabel = (typeId: string | undefined) =>
    typeId ? presentation?.object_types[typeId]?.label ?? typeId : "";

  useEffect(() => {
    if (value || !q || q !== query.trim()) return;
    const controller = new AbortController();
    api.get("entities/search", { searchParams: { q }, signal: controller.signal }).json()
      .then(raw => { if (!controller.signal.aborted) setHits({ q, items: entitySearchSchema.parse(raw).items, error: "" }); })
      .catch(async (cause: unknown) => {
        if (controller.signal.aborted || isAbort(cause)) return;
        const error = await failureMessage(cause, FORM_FAILED);
        if (!controller.signal.aborted) setHits({ q, items: [], error });
      });
    return () => controller.abort();
  }, [api, q, query, value]);

  if (value) {
    const type = typeLabel(value.type_id);
    return (
      <div className="flex items-center justify-between gap-2 rounded-md border border-border px-3 py-1.5">
        <span className="text-sm text-foreground">{type ? `${value.name ?? value.id} · ${type}` : value.name ?? value.id}</span>
        <Button type="button" variant="ghost" size="xs" onClick={() => { setQuery(""); onPick(null); }}>
          {`Change ${label}`}
        </Button>
      </div>
    );
  }

  const current = hits && hits.q === q ? hits : null;
  const items = (current?.items ?? []).filter(item => !objectTypes.length || objectTypes.includes(item.type_id));
  return (
    <div className="flex flex-col gap-1.5">
      <Input aria-label={`Search for ${label}`} placeholder={`Search for ${label}…`} value={query}
        onChange={event => setQuery(event.target.value)} />
      {current?.error && <p role="alert" className="text-sm text-destructive">{current.error}</p>}
      {current && !current.error && !items.length && <p className="text-sm text-muted-foreground">No matches</p>}
      {items.length > 0 && (
        <ul className="flex max-h-40 flex-col gap-1 overflow-y-auto">
          {items.map(item => (
            <li key={item.id}>
              <button type="button" aria-label={`Choose ${item.name} (${typeLabel(item.type_id)})`}
                className="flex w-full items-center justify-between gap-2 rounded-md px-3 py-1.5 text-left text-sm hover:bg-muted"
                onClick={() => onPick({ id: item.id, name: item.name, type_id: item.type_id })}>
                <span className="text-foreground">{item.name}</span>
                <span className="text-xs text-muted-foreground">{typeLabel(item.type_id)}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
