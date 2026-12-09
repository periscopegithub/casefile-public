import { useEffect, useState } from "react";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { cn } from "../lib/utils";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { entriesOf, GROUPS } from "../typeContracts";
import type { TypeDefinition, TypeEntry, TypeKind } from "../typeContracts";
import { Button } from "../ui/button";
import { DefinitionView } from "./DefinitionView";
import { PendingTypeChanges } from "./PendingTypeChanges";
import { loadVersions } from "./schemaRequests";
import { useSchemaUrl } from "./schemaUrl";
import { StatusEditor, TypeEditor } from "./TypeEditor";
import { schemaOf, TypeSchemaGraph } from "./TypeSchemaGraph";
import { TypeStatusBadge } from "./TypeStatusBadge";
import { useTypeRegistry } from "./useTypeRegistry";

type Mode = { readonly kind: "view" } | { readonly kind: "version" } | { readonly kind: "status" }
  | { readonly kind: "new"; readonly type: TypeKind };
type Versions = { readonly key: string; readonly items: readonly TypeDefinition[] };

export function TypesTab() {
  const api = useApi();
  const [url, setUrl] = useSchemaUrl();
  const { registry, error, reload } = useTypeRegistry();
  const [mode, setMode] = useState<Mode>({ kind: "view" });
  const [version, setVersion] = useState(0);
  const [versions, setVersions] = useState<Versions | null>(null);
  const [message, setMessage] = useState("");
  const [sentCount, setSentCount] = useState(0);
  const all = GROUPS.flatMap(group => entriesOf(registry, group.kind));
  const entry: TypeEntry | undefined = all.find(item => item.kind === url.kind && item.id === url.type) ?? all[0];
  const key = entry ? JSON.stringify([entry.kind, entry.id, entry.latest_version]) : "";
  const selection = `${url.kind}:${url.type}`;
  const [shownSelection, setShownSelection] = useState(selection);
  if (shownSelection !== selection) {
    setShownSelection(selection);
    setMode({ kind: "view" });
    setVersion(0);
  }
  const shown = !entry || !version || version === entry.latest_version ? entry?.definition
    : versions?.key === key ? versions.items.find(item => item.version === version) : undefined;
  useEffect(() => {
    setMessage("");
    if (!entry || !version || version === entry.latest_version || versions?.key === key) return;
    const controller = new AbortController();
    loadVersions(api, entry.kind, entry.id, controller.signal)
      .then(items => { if (!controller.signal.aborted) setVersions({ key, items }); })
      .catch(async (cause: unknown) => {
        const text = await errorMessage(cause);
        if (!controller.signal.aborted) setMessage(text);
      });
    return () => controller.abort();
  }, [api, key, version]);
  const choose = (item: TypeEntry) => {
    setUrl({ kind: item.kind, type: item.id });
    setMode({ kind: "view" });
    setVersion(0);
  };
  const done = () => setMode({ kind: "view" });
  const sent = () => setSentCount(count => count + 1);
  const editorProps = registry ? { registry, onCancel: done, onSent: sent } : null;
  return (
    <section className="flex flex-col gap-4" aria-label="Types">
      <p className="text-sm text-muted-foreground">
        The Ontograph schema: object types, the links allowed between them, the value types that limit properties and the
        interfaces types share. Changes take effect only after an eligible approver approves them.
      </p>
      <PendingTypeChanges key={sentCount} registry={registry} />
      {error && <div role="alert" className="flex items-center gap-3 text-sm text-destructive">
        <p>{error}</p>
        <Button type="button" variant="outline" size="sm" onClick={reload}>Retry</Button>
      </div>}
      {!registry && !error && <p role="status" className="text-sm text-muted-foreground">Loading types…</p>}
      {registry && editorProps && <div className="grid grid-cols-[260px_minmax(0,1fr)] gap-6">
        <nav aria-label="Type list" className="flex flex-col gap-4">
          {GROUPS.map(group => <section key={group.kind} aria-label={group.label} className="flex flex-col gap-2">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-sm font-semibold">{group.label}</h3>
              <Button type="button" variant="outline" size="sm" onClick={() => setMode({ kind: "new", type: group.kind })}>
                New {group.noun}
              </Button>
            </div>
            {!entriesOf(registry, group.kind).length && <p className="text-sm text-muted-foreground">None yet.</p>}
            <ul className="flex flex-col gap-1">{entriesOf(registry, group.kind).map(item => {
              const pressed = item === entry && mode.kind !== "new";
              return <li key={item.id}>
                <button type="button" aria-pressed={pressed} onClick={() => choose(item)}
                  className={cn("flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left text-sm",
                    "hover:bg-muted", pressed && "bg-muted font-medium")}>
                  <span className="truncate">{item.label}</span>
                  <span className="flex shrink-0 items-center gap-1 text-xs text-muted-foreground">
                    <TypeStatusBadge status={item.status} /> v{item.latest_version}
                  </span>
                </button>
              </li>;
            })}</ul>
          </section>)}
        </nav>
        <div className="flex min-w-0 flex-col gap-4">
          {mode.kind === "new" ? <TypeEditor key={`new:${mode.type}`} kind={mode.type} entry={null} {...editorProps} />
            : !entry ? <p className="text-sm">No types are defined yet.</p> : <>
              <div className="flex flex-col gap-1">
                <p className="text-xs tracking-wide text-muted-foreground">
                  {GROUPS.find(group => group.kind === entry.kind)?.noun.toUpperCase()} · {entry.id}
                </p>
                <h2 className="text-lg font-semibold">{entry.label}</h2>
                <p className="flex items-center gap-2 text-sm">
                  <TypeStatusBadge status={entry.status} /> Latest v{entry.latest_version}
                  {entry.kind === "value" && entry.used_by.length > 0 && ` · used by ${entry.used_by.join(", ")}`}
                  {entry.kind === "interface" && entry.implementers.length > 0
                    && ` · implemented by ${entry.implementers.join(", ")}`}
                </p>
              </div>
              {mode.kind === "version" ? <TypeEditor key={`edit:${key}`} kind={entry.kind} entry={entry} {...editorProps} />
                : mode.kind === "status" ? <StatusEditor key={`status:${key}`} entry={entry} {...editorProps} /> : <>
                  <div className="flex gap-2">
                    <Button type="button" onClick={() => setMode({ kind: "version" })}>Propose new version</Button>
                    <Button type="button" variant="outline" onClick={() => setMode({ kind: "status" })}>
                      Propose status change
                    </Button>
                  </div>
                  <div className="flex max-w-xs flex-col gap-1">
                    <label htmlFor="type-version" className="text-sm font-medium">Version</label>
                    <select id="type-version" className={SELECT_CLASS} value={version || entry.latest_version}
                      onChange={event => setVersion(Number(event.target.value))}>
                      {[...entry.versions].reverse().map(item => <option key={item} value={item}>
                        v{item}{item === entry.latest_version ? " (latest)" : ""}</option>)}
                    </select>
                  </div>
                  {message && <p role="alert" className="text-sm text-destructive">{message}</p>}
                  {shown ? <DefinitionView kind={entry.kind} definition={shown} registry={registry} />
                    : !message && <p role="status" className="text-sm text-muted-foreground">Loading version…</p>}
                  {(entry.kind === "object" || entry.kind === "link") && <TypeSchemaGraph {...schemaOf(registry)} />}
                </>}
            </>}
        </div>
      </div>}
    </section>
  );
}
