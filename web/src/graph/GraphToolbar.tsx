import { useEffect, useRef, useState } from "react";
import type { KeyboardEvent } from "react";
import { Filter, Maximize, Maximize2, Search, Tag, ZoomIn, ZoomOut } from "lucide-react";
import { entitySearchSchema } from "../api/contracts";
import type { EntityHit } from "../api/contracts";
import { useApi } from "../api/session";
import { usePresentation } from "../api/usePresentation";
import { typeIcon } from "../shell/typeIcons";
import { Checkbox } from "../ui/checkbox";
import { Popover, PopoverContent, PopoverTrigger } from "../ui/popover";
import { DEFAULT_COLOR, DEFAULT_ICON, shownCount } from "./graphModel";
import type { CountRow } from "./graphModel";
import { ViewsPopover } from "./ViewsPopover";
import type { ViewsPopoverProps } from "./ViewsPopover";

const SEARCH_DEBOUNCE_MS = 300;
const MAX_QUERY = 200;

const searchText = (query: string) => Array.from(query.replaceAll("\u0000", "").trim()).slice(0, MAX_QUERY).join("");

const triggerClass = "flex h-8 shrink-0 items-center whitespace-nowrap gap-1.5 rounded-md border border-slate-600 bg-slate-800 px-2.5 text-xs text-slate-300 transition-colors hover:text-white";
const iconButtonClass = "flex size-8 items-center justify-center rounded-md transition-colors";
const toggleClass = (on: boolean) => `${iconButtonClass} ${on ? "bg-slate-700 text-white" : "text-slate-400 hover:text-white"}`;

function FilterPopover({ rows, label, triggerLabel, Icon, onToggle, onSet }: {
  readonly rows: readonly CountRow[]; readonly label: string; readonly triggerLabel: string;
  readonly Icon: typeof Filter; readonly onToggle: (id: string) => void;
  readonly onSet: (hidden: ReadonlySet<string>) => void;
}) {
  const { shown, total } = shownCount(rows);
  const allShown = shown === total;
  return (
    <Popover>
      <PopoverTrigger className={triggerClass} aria-label={`${triggerLabel}: ${shown} of ${total} visible`}>
        <Icon className="size-3.5" />
        <span>{label} ({shown}/{total})</span>
      </PopoverTrigger>
      <PopoverContent className="w-56 gap-0 border-slate-700 bg-slate-900 p-0" align="start" sideOffset={8}>
        <div className="max-h-64 overflow-y-auto">
          <label className="flex cursor-pointer items-center gap-2 border-b border-slate-700 px-3 py-2 text-sm text-slate-300 hover:bg-slate-800">
            <Checkbox aria-label="Select All" checked={allShown && total > 0}
              onCheckedChange={() => onSet(allShown ? new Set(rows.map(row => row.id)) : new Set())} />
            <span className="font-medium">Select All</span>
          </label>
          {rows.map(row => {
            const RowIcon = row.icon === undefined ? null : typeIcon(row.icon);
            return (
              <label key={row.id}
                className="flex cursor-pointer items-center gap-2 px-3 py-1.5 text-sm text-slate-300 hover:bg-slate-800">
                <Checkbox aria-label={row.label} checked={!row.hidden} onCheckedChange={() => onToggle(row.id)} />
                {RowIcon && <RowIcon className="size-3.5 shrink-0" style={{ color: row.color ?? DEFAULT_COLOR }} />}
                <span className="flex-1">{row.label}</span>
                <span className="text-xs text-slate-500">{row.count}</span>
              </label>
            );
          })}
        </div>
      </PopoverContent>
    </Popover>
  );
}

function EntitySearch({ onAdd }: { readonly onAdd: (hit: EntityHit) => void }) {
  const api = useApi();
  const { presentation } = usePresentation();
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<readonly EntityHit[]>([]);
  const [showResults, setShowResults] = useState(false);
  const [searching, setSearching] = useState(false);
  const debounce = useRef<ReturnType<typeof setTimeout> | null>(null);
  const running = useRef<AbortController | null>(null);
  const container = useRef<HTMLDivElement>(null);

  useEffect(() => {
    // pointerdown, not mousedown: the canvas zoom handler stops mousedown from reaching the document.
    const onPointerDown = (event: PointerEvent) => {
      if (container.current && event.target instanceof Node && !container.current.contains(event.target)) {
        setShowResults(false);
      }
    };
    document.addEventListener("pointerdown", onPointerDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      if (debounce.current) clearTimeout(debounce.current);
      running.current?.abort();
    };
  }, []);

  const search = (raw: string) => {
    running.current?.abort();
    running.current = null;
    const q = searchText(raw);
    if (!q) {
      setResults([]);
      setShowResults(false);
      setSearching(false);
      return;
    }
    const controller = new AbortController();
    running.current = controller;
    setSearching(true);
    setShowResults(true);
    api.get("entities/search", { searchParams: { q }, signal: controller.signal }).json()
      .then(raw => {
        if (controller.signal.aborted) return;
        const hits = entitySearchSchema.parse(raw).items;
        setResults(hits);
        setShowResults(hits.length > 0);
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        setResults([]);
        setShowResults(false);
      })
      .finally(() => { if (!controller.signal.aborted) setSearching(false); });
  };

  const typed = (value: string) => {
    setQuery(value);
    if (debounce.current) clearTimeout(debounce.current);
    debounce.current = setTimeout(() => search(value), SEARCH_DEBOUNCE_MS);
  };

  const keyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Enter") {
      if (debounce.current) clearTimeout(debounce.current);
      search(query);
    }
    if (event.key === "Escape") setShowResults(false);
  };

  const choose = (hit: EntityHit) => {
    onAdd(hit);
    setQuery("");
    setResults([]);
    setShowResults(false);
  };

  return (
    <div ref={container} className="relative">
      <Search className="absolute left-2 top-1/2 size-4 -translate-y-1/2 text-slate-400" />
      <input type="text" value={query} aria-label="Search entities to add" placeholder="Search entities…"
        onChange={event => typed(event.target.value)} onKeyDown={keyDown}
        onFocus={() => { if (results.length > 0) setShowResults(true); }}
        className="h-8 w-48 rounded-md border border-slate-600 bg-slate-800 pl-8 pr-2 text-sm text-white placeholder:text-slate-500 focus:border-slate-500 focus:outline-none" />
      {showResults && (
        <div className="absolute left-0 top-full mt-1 max-h-60 w-64 overflow-y-auto rounded-md border border-slate-700 bg-slate-900 shadow-lg">
          {searching && <p className="px-3 py-2 text-xs text-slate-400">Searching…</p>}
          <ul role="list" aria-label="Search results">
            {results.map(hit => {
              const shown = presentation && Object.hasOwn(presentation.object_types, hit.type_id)
                ? presentation.object_types[hit.type_id] : undefined;
              const typeLabel = shown?.label ?? hit.type_id;
              const HitIcon = typeIcon(shown?.icon ?? DEFAULT_ICON);
              return (
                <li key={hit.id}>
                  <button type="button" aria-label={`Add ${hit.name} (${typeLabel})`} onClick={() => choose(hit)}
                    className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm text-slate-200 hover:bg-slate-800">
                    <HitIcon className="size-4 shrink-0" style={{ color: shown?.color ?? DEFAULT_COLOR }} />
                    <span className="truncate">{hit.name}</span>
                    <span className="ml-auto text-xs text-slate-500">{typeLabel}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}

export function GraphToolbar(props: {
  readonly typeRows: readonly CountRow[]; readonly linkRows: readonly CountRow[];
  readonly onToggleType: (id: string) => void; readonly onSetTypes: (hidden: ReadonlySet<string>) => void;
  readonly onToggleLinkType: (id: string) => void; readonly onSetLinkTypes: (hidden: ReadonlySet<string>) => void;
  readonly scaleByConnections: boolean; readonly onToggleScale: () => void;
  readonly showLinkLabels: boolean; readonly onToggleLinkLabels: () => void;
  readonly onZoom: (factor: number) => void; readonly onFit: () => void;
  readonly onAdd: (hit: EntityHit) => void; readonly views: ViewsPopoverProps;
}) {
  const labelsTitle = props.showLinkLabels ? "Hide link labels" : "Show link labels";
  return (
    <div className="absolute left-1/2 top-4 z-10 flex w-max max-w-[calc(100%-2rem)] -translate-x-1/2 flex-wrap items-center justify-center gap-2 rounded-lg border border-slate-700 bg-slate-900/90 px-3 py-2 shadow-lg backdrop-blur">
      <EntitySearch onAdd={props.onAdd} />
      <div className="h-6 w-px bg-slate-700" />
      <FilterPopover rows={props.typeRows} label="Entity Types" triggerLabel="Filter entity types" Icon={Filter}
        onToggle={props.onToggleType} onSet={props.onSetTypes} />
      <FilterPopover rows={props.linkRows} label="Link labels" triggerLabel="Filter link labels" Icon={Tag}
        onToggle={props.onToggleLinkType} onSet={props.onSetLinkTypes} />
      <div className="h-6 w-px bg-slate-700" />
      <button type="button" className={toggleClass(props.scaleByConnections)} onClick={props.onToggleScale}
        title="Scale by connections" aria-label="Scale by connections" aria-pressed={props.scaleByConnections}>
        <Maximize2 className="size-4" />
      </button>
      <button type="button" className={toggleClass(props.showLinkLabels)} onClick={props.onToggleLinkLabels}
        title={labelsTitle} aria-label={labelsTitle} aria-pressed={props.showLinkLabels}>
        <Tag className="size-4" />
      </button>
      <div className="h-6 w-px bg-slate-700" />
      <button type="button" className={`${iconButtonClass} text-slate-400 hover:text-white`}
        onClick={() => props.onZoom(1.5)} title="Zoom in" aria-label="Zoom in">
        <ZoomIn className="size-4" />
      </button>
      <button type="button" className={`${iconButtonClass} text-slate-400 hover:text-white`}
        onClick={() => props.onZoom(1 / 1.5)} title="Zoom out" aria-label="Zoom out">
        <ZoomOut className="size-4" />
      </button>
      <button type="button" className={`${iconButtonClass} text-slate-400 hover:text-white`} onClick={props.onFit}
        title="Fit to screen" aria-label="Fit to screen">
        <Maximize className="size-4" />
      </button>
      <div className="h-6 w-px bg-slate-700" />
      <ViewsPopover {...props.views} />
    </div>
  );
}
