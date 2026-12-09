import { HTTPError } from "ky";
import { useContext, useEffect, useSyncExternalStore } from "react";
import { api } from "../api/client";
import { SessionContext } from "../api/session";
import { sourceDetailSchema } from "../sources/sourcesContracts";
import { citationNumbers, citedReferences, evidenceReferences } from "./referenceText";
import type { Run } from "./runContracts";

// One read per token and evidence id for the page's life; null means the reader has no label for it.
const labels = new Map<string, string | null>();
const pending = new Set<string>();
const listeners = new Set<() => void>();
let version = 0;

function changed() {
  version += 1;
  for (const listener of listeners) listener();
}
function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}
const snapshot = () => version;
const labelKey = (token: string, evidenceId: string) => JSON.stringify([token, evidenceId]);

function load(token: string, evidenceId: string) {
  const key = labelKey(token, evidenceId);
  if (labels.has(key) || pending.has(key)) return;
  pending.add(key);
  void api(token).get(`sources/${encodeURIComponent(evidenceId)}`).json()
    .then(raw => {
      const parsed = sourceDetailSchema.safeParse(raw);
      labels.set(key, parsed.success && parsed.data.source_label ? parsed.data.source_label : null);
    })
    .catch((cause: unknown) => {
      if (cause instanceof HTTPError && cause.response.status < 500) labels.set(key, null);
    })
    .finally(() => { pending.delete(key); changed(); });
}

export function useSourceLabels(evidenceIds: readonly string[]): ReadonlyMap<string, string> {
  const token = useContext(SessionContext)?.token ?? null;
  useSyncExternalStore(subscribe, snapshot, snapshot);
  const wanted = JSON.stringify(evidenceIds);
  useEffect(() => {
    if (token === null) return;
    for (const id of JSON.parse(wanted) as string[]) load(token, id);
  }, [token, wanted]);
  const known = new Map<string, string>();
  if (token === null) return known;
  for (const id of evidenceIds) {
    const label = labels.get(labelKey(token, id));
    if (label) known.set(id, label);
  }
  return known;
}

export function sourcesUsedText(sourceLabels: readonly string[]): string | null {
  const unique = [...new Set(sourceLabels)];
  return unique.length ? `Sources used: ${unique.join(", ")}` : null;
}

export function citedEvidenceIds(run: Run): readonly string[] {
  const ids: string[] = [];
  const analytical = run.analytical_result;
  if (analytical) {
    const cited = citedReferences(analytical);
    for (const [index] of citationNumbers(analytical)) {
      const reference = cited[index];
      if (reference?.kind === "evidence") ids.push(reference.evidence_id);
    }
  }
  if (run.result) {
    const references = evidenceReferences(run.result);
    for (const [index] of citationNumbers(run.result)) {
      const reference = references[index];
      if (reference) ids.push(reference.evidence_id);
    }
  }
  return [...new Set(ids)];
}

export function SourcesUsed({ evidenceIds }: { readonly evidenceIds: readonly string[] }) {
  const known = useSourceLabels(evidenceIds);
  const text = sourcesUsedText(evidenceIds.flatMap(id => known.get(id) ?? []));
  return text ? <p className="text-xs text-muted-foreground">{text}</p> : null;
}
