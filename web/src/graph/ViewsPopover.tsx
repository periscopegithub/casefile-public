import { useRef, useState } from "react";
import { Bookmark, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import type { GraphState, GraphView } from "../graphContracts";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "../ui/popover";
import { deleteView, listViews, saveView } from "./graphApi";

export type ViewsPopoverProps = {
  readonly openView: { readonly id: string; readonly name: string; readonly version: number } | null;
  readonly canSave: boolean;
  readonly currentState: () => GraphState;
  readonly onOpen: (view: GraphView) => void;
  readonly onSaved: (view: GraphView) => void;
  readonly onDeleted: (view: GraphView) => void;
};

const NAME_LIMIT = 100;

const byName = (views: readonly GraphView[]) =>
  [...views].sort((left, right) => left.name < right.name ? -1 : left.name > right.name ? 1 : 0);

export function ViewsPopover({ openView, canSave, currentState, onOpen, onSaved, onDeleted }: ViewsPopoverProps) {
  const api = useApi();
  const [views, setViews] = useState<readonly GraphView[] | null>(null);
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const listing = useRef<AbortController | null>(null);

  const fail = async (cause: unknown) => {
    setError(await errorMessage(cause));
    setBusy(false);
  };

  const opened = (open: boolean) => {
    listing.current?.abort();
    listing.current = null;
    if (!open) return;
    const controller = new AbortController();
    listing.current = controller;
    setViews(null);
    setError("");
    listViews(api, controller.signal)
      .then(found => { if (!controller.signal.aborted) setViews(byName(found)); })
      .catch(async (cause: unknown) => {
        if (controller.signal.aborted) return;
        setViews([]);
        setError(await errorMessage(cause));
      });
  };

  const stored = (view: GraphView) => {
    setViews(current => byName([...(current ?? []).filter(item => item.id !== view.id), view]));
    setBusy(false);
    toast.success(`Saved view “${view.name}”`);
    onSaved(view);
  };

  const save = (id: string, viewName: string, version: number) => {
    if (busy) return;
    setBusy(true);
    setError("");
    saveView(api, id, { name: viewName, expected_version: version, state: currentState() })
      .then(stored)
      .catch(fail);
  };

  const remove = (view: GraphView) => {
    if (busy) return;
    setBusy(true);
    setError("");
    deleteView(api, view.id, view.version)
      .then(shown => {
        setViews(current => (current ?? []).filter(item => item.id !== view.id));
        setBusy(false);
        toast.success(`Deleted view “${shown.name}”`);
        onDeleted(shown);
      })
      .catch(fail);
  };

  const trimmed = name.trim();
  return (
    <Popover onOpenChange={opened}>
      <PopoverTrigger aria-label="Saved views"
        className="flex h-8 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md border border-slate-600 bg-slate-800 px-2.5 text-xs text-slate-300 transition-colors hover:text-white">
        <Bookmark className="size-3.5" />
        <span>Views</span>
      </PopoverTrigger>
      <PopoverContent className="w-72 border-slate-700 bg-slate-900 p-3" align="end" sideOffset={8}>
        <h2 className="text-sm font-semibold text-slate-200">Saved views</h2>
        {error && <p role="alert" className="text-xs text-destructive">{error}</p>}
        {views === null && <p className="text-xs text-slate-400">Loading views…</p>}
        {views !== null && views.length === 0 && <p className="text-xs text-slate-400">No saved views yet.</p>}
        {views !== null && views.length > 0 && (
          <ul className="max-h-48 overflow-y-auto">
            {views.map(view => (
              <li key={view.id} className="flex items-center gap-1">
                <button type="button" aria-label={`Open view ${view.name}`} onClick={() => onOpen(view)}
                  className="flex-1 truncate rounded-md px-2 py-1.5 text-left text-sm text-slate-200 hover:bg-slate-800">
                  {view.name}
                </button>
                <button type="button" aria-label={`Delete view ${view.name}`} title={`Delete view ${view.name}`}
                  disabled={busy} onClick={() => remove(view)}
                  className="flex size-7 items-center justify-center rounded-md text-slate-400 transition-colors hover:text-white">
                  <Trash2 className="size-3.5" />
                </button>
              </li>
            ))}
          </ul>
        )}
        <div className="flex flex-col gap-2 border-t border-slate-700 pt-2">
          <Input aria-label="View name" maxLength={NAME_LIMIT} value={name} placeholder="View name"
            onChange={event => setName(event.target.value)} />
          {!canSave && <p className="text-xs text-slate-400">Add entities before saving a view.</p>}
          <Button size="sm" disabled={busy || !canSave || trimmed === ""}
            onClick={() => save(crypto.randomUUID(), trimmed, 0)}>
            Save as new view
          </Button>
          {openView && (
            <Button size="sm" variant="outline" disabled={busy || !canSave}
              onClick={() => save(openView.id, openView.name, openView.version)}>
              Update “{openView.name}”
            </Button>
          )}
        </div>
      </PopoverContent>
    </Popover>
  );
}
