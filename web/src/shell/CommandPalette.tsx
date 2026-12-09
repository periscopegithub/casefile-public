import { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { errorMessage } from "../api/client";
import { entitySearchSchema } from "../api/contracts";
import type { EntityHit, Presentation } from "../api/contracts";
import { useApi, useSession } from "../api/session";
import { usePresentation } from "../api/usePresentation";
import { href } from "../router/routes";
import { Command, CommandGroup, CommandInput, CommandItem, CommandList } from "../ui/command";
import { Dialog, DialogContent, DialogTitle } from "../ui/dialog";
import { filterPages, pageLinks } from "./navigation";
import { typeIcon } from "./typeIcons";

const SEARCH_DELAY_MS = 300;
const MAX_QUERY = 200;

export function searchText(query: string): string {
  return Array.from(query.replaceAll("\u0000", "").trim()).slice(0, MAX_QUERY).join("");
}

type Result = { readonly query: string; readonly hits: readonly EntityHit[]; readonly error: string };
type HitGroup = { readonly typeId: string; readonly hits: readonly EntityHit[] };

const emptyResult: Result = { query: "", hits: [], error: "" };

function groupHits(hits: readonly EntityHit[]): HitGroup[] {
  const groups: { typeId: string; hits: EntityHit[] }[] = [];
  for (const hit of hits) {
    const last = groups.at(-1);
    if (last && last.typeId === hit.type_id) last.hits.push(hit);
    else groups.push({ typeId: hit.type_id, hits: [hit] });
  }
  return groups;
}

function typeLabels(presentation: Presentation | null, typeId: string) {
  const type = presentation && Object.hasOwn(presentation.object_types, typeId)
    ? presentation.object_types[typeId] : undefined;
  return { plural: type?.plural ?? typeId, label: type?.label ?? typeId, icon: typeIcon(type?.icon ?? "") };
}

export function CommandPalette({ open, onOpenChange }: {
  readonly open: boolean; readonly onOpenChange: (open: boolean) => void;
}) {
  const navigate = useNavigate();
  const { session } = useSession();
  const client = useApi();
  const { presentation } = usePresentation();
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<Result>(emptyResult);
  const [selection, setSelection] = useState({ key: "", value: "" });
  const searchable = session.team !== null;
  const q = searchText(query);

  useEffect(() => {
    if (!open) {
      setQuery("");
      setResult(emptyResult);
      setSelection({ key: "", value: "" });
    }
  }, [open]);

  useEffect(() => {
    const text = searchText(query);
    if (!open || !searchable || !text) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      client.get("entities/search", { searchParams: { q: text }, signal: controller.signal }).json()
        .then(raw => {
          if (!controller.signal.aborted) setResult({ query: text, hits: entitySearchSchema.parse(raw).items, error: "" });
        })
        .catch(async (caught: unknown) => {
          if (controller.signal.aborted) return;
          const message = await errorMessage(caught);
          if (!controller.signal.aborted) setResult({ query: text, hits: [], error: message });
        });
    }, SEARCH_DELAY_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [client, open, query, searchable]);

  const settled = !q || !searchable || result.query === q;
  const hits = searchable && q && result.query === q && presentation
    ? result.hits.filter(hit => Object.hasOwn(presentation.object_types, hit.type_id)) : [];
  const error = searchable && q && result.query === q ? result.error : "";
  const pages = filterPages(pageLinks(session), q);
  const values = [...hits.map(hit => `entity:${hit.id}`), ...pages.map(page => `page:${page.href}`)];
  const itemsKey = values.join("\n");
  const value = selection.key === itemsKey ? selection.value : values[0] ?? "";

  function go(target: string) {
    void navigate(target);
    onOpenChange(false);
  }

  return (
    <Dialog open={open} onOpenChange={next => onOpenChange(next)}>
      <DialogContent showCloseButton={false} className="top-1/3 translate-y-0 overflow-hidden rounded-xl! p-0 xl:max-w-xl">
        <DialogTitle className="sr-only">Search Ontograph</DialogTitle>
        <Command shouldFilter={false} vimBindings={false} value={value}
          onValueChange={next => setSelection({ key: itemsKey, value: next })}>
          <CommandInput placeholder="Search entities and pages" aria-label="Search entities and pages"
            value={query} onValueChange={setQuery} />
          <CommandList className="max-h-96">
            {!settled && <p role="status" className="px-3 py-2 text-sm text-muted-foreground">Searching…</p>}
            {error && <p role="alert" className="px-3 py-2 text-sm text-destructive">{error}</p>}
            {q && settled && !error && values.length === 0 && (
              <p className="px-3 py-6 text-center text-sm text-muted-foreground">No results.</p>
            )}
            {groupHits(hits).map((group, index) => {
              const labels = typeLabels(presentation, group.typeId);
              const Icon = labels.icon;
              return (
                <CommandGroup key={`${group.typeId}:${index}`} heading={labels.plural}>
                  {group.hits.map(hit => (
                    <CommandItem key={hit.id} value={`entity:${hit.id}`}
                      onSelect={() => go(href("entity", { typeId: hit.type_id, objectId: hit.id }))}>
                      <Icon aria-hidden="true" />
                      <span className="truncate">{hit.name}</span>
                      <span className="ml-auto text-xs text-muted-foreground">{labels.label}</span>
                    </CommandItem>
                  ))}
                </CommandGroup>
              );
            })}
            {pages.length > 0 && (
              <CommandGroup heading="Pages">
                {pages.map(page => (
                  <CommandItem key={page.href} value={`page:${page.href}`} onSelect={() => go(page.href)}>
                    {page.label}
                  </CommandItem>
                ))}
              </CommandGroup>
            )}
          </CommandList>
        </Command>
      </DialogContent>
    </Dialog>
  );
}
