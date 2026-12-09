import { useEffect, useState, type JSX } from "react";
import { errorMessage } from "../api/client";
import type { EntityHit, Presentation } from "../api/contracts";
import { useApi } from "../api/session";
import { usePresentation } from "../api/usePresentation";
import { buttonVariants } from "../ui/button";
import { searchMentionObjects } from "./contextMentionApi";

export type ContextMentionsProps = {
  readonly query: string;
  readonly selectedIds: readonly string[];
  readonly disabled: boolean;
  readonly id: string;
  readonly activeId?: string | undefined;
  readonly onObject: (object: { readonly id: string; readonly name: string }) => void;
  readonly onPreview: (objectId: string) => void;
  readonly onEmpty?: (() => void) | undefined;
};

type Resource<T> = { readonly status: "loading" } | { readonly status: "ready"; readonly value: T }
  | { readonly status: "error"; readonly message: string };

export function ContextMentions(props: ContextMentionsProps): JSX.Element {
  if (props.disabled) return <section aria-label="Context mentions"><p role="status">Context selection is unavailable.</p></section>;
  return <MentionChoices key={props.query.trim()} {...props} />;
}

function fallbackLabel(typeId: string): string {
  const words = typeId.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

// Groups follow the presentation's type order; types it does not list come after, by label.
function byType(items: readonly EntityHit[], presentation: Presentation | null) {
  const order = Object.keys(presentation?.object_types ?? {});
  const groups = new Map<string, EntityHit[]>();
  for (const item of items) groups.set(item.type_id, [...groups.get(item.type_id) ?? [], item]);
  const rank = (type: string) => { const index = order.indexOf(type); return index < 0 ? order.length : index; };
  return [...groups].map(([type, objects]) => ({ type, objects,
    label: presentation?.object_types[type]?.plural ?? fallbackLabel(type) }))
    .sort((left, right) => rank(left.type) - rank(right.type) || left.label.localeCompare(right.label));
}

function MentionChoices({ query, selectedIds, id, activeId, onObject, onPreview, onEmpty }: ContextMentionsProps): JSX.Element {
  const api = useApi();
  const { presentation } = usePresentation();
  const text = query.trim();
  const selected = new Set(selectedIds);
  const limitReached = selected.size >= 5;
  const [hits, setHits] = useState<Resource<readonly EntityHit[]>>(text ? { status: "loading" } : { status: "ready", value: [] });
  useEffect(() => {
    if (text && hits.status === "ready" && !hits.value.length) onEmpty?.();
  }, [text, hits, onEmpty]);
  useEffect(() => {
    if (!text) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      searchMentionObjects(api, text, controller.signal)
        .then(value => { if (!controller.signal.aborted) setHits({ status: "ready", value }); })
        .catch(async (cause: unknown) => {
          if (controller.signal.aborted) return;
          const message = await errorMessage(cause);
          if (!controller.signal.aborted) setHits({ status: "error", message });
        });
    }, 250);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [api, text]);

  // Option ids come from the record kind and id, so aria-activedescendant survives reloads and selection changes.
  const part = (kind: string, ...keys: readonly string[]) => `${id}-${kind}-${keys.map(encodeURIComponent).join("/")}`;
  const groups = hits.status === "ready" ? byType(hits.value, presentation) : [];
  const enabled = (object: EntityHit) => !limitReached && !selected.has(object.id);
  const previewable = groups.flatMap(group => group.objects).find(object => part("object", object.id) === activeId && enabled(object));
  return <section aria-label="Context mentions" className="flex flex-col gap-3 p-2 text-sm">
    {hits.status === "loading" && <p role="status">Loading entities…</p>}
    {hits.status === "error" && <p role="alert" className="text-destructive">Could not load entities: {hits.message}</p>}
    {limitReached && <p role="status">{selected.size} objects selected. Remove one to add another.</p>}
    {text && hits.status === "ready" && hits.value.length === 0 && <p role="status">No matching entities.</p>}
    <div role="listbox" id={id} aria-label="Attach entities" aria-busy={hits.status === "loading"}
      className="flex flex-col gap-4" onMouseDown={event => event.preventDefault()}>
      {groups.map(group => <ul role="group" key={group.type} aria-labelledby={part("type", group.type)} className="m-0 flex list-none flex-col gap-1 p-0">
        <li role="presentation" id={part("type", group.type)} className="mb-1 text-xs font-semibold">{group.label}</li>
        {group.objects.map(object => {
          const option = part("object", object.id), available = enabled(object);
          return <li role="option" key={object.id} id={option} data-object-id={object.id} aria-selected={available && option === activeId}
            aria-disabled={!available} onClick={() => { if (available) onObject({ id: object.id, name: object.name }); }}
            className="min-h-10 cursor-pointer rounded-md border border-border bg-card px-3 py-2 [overflow-wrap:anywhere] hover:bg-muted aria-selected:outline-2 aria-selected:-outline-offset-2 aria-selected:outline-primary aria-disabled:cursor-not-allowed aria-disabled:opacity-55">
            {object.name}<small className="block font-mono text-xs text-muted-foreground">{object.id}{selected.has(object.id) ? " · Selected" : ""}</small>
          </li>;
        })}
      </ul>)}
    </div>
    {groups.length > 0 && <p className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground"><span>Enter attaches · Shift+Enter previews</span>
      <button type="button" className={buttonVariants({ variant: "outline", size: "xs" })} disabled={!previewable}
        onClick={() => { if (previewable) onPreview(previewable.id); }}>Preview</button></p>}
  </section>;
}
