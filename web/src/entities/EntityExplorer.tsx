import { useCallback, useEffect, useMemo, useState } from "react";
import { useQueryStates } from "nuqs";
import { useNavigate } from "react-router";
import { usePresentation } from "../api/usePresentation";
import { useViewContext } from "../copilot/viewContext";
import type { ViewSnapshot } from "../copilot/viewContextContract";
import { href } from "../router/routes";
import { groupTypes } from "../shell/navigation";
import { EntitySearchInput } from "./EntitySearchInput";
import { EntityLoading, EntityTable } from "./EntityTable";
import { EntityTypeTabs } from "./EntityTypeTabs";
import { FloatingActionBar } from "./FloatingActionBar";
import { FloatingEntityCard } from "./FloatingEntityCard";
import {
  entityListParsers, listView, MAX_COMPARE, MAX_SELECTION, nextSort, pageCount, pendingListView, queryBody,
  resolveListState, typeOf,
} from "./entityUrlState";
import { useEntityPage } from "./useEntityPage";

export function EntityExplorer() {
  const [raw, setRaw] = useQueryStates(entityListParsers, { shallow: false });
  const { presentation, error } = usePresentation();
  const navigate = useNavigate();
  const [selected, setSelected] = useState<readonly string[]>([]);
  const [cardId, setCardId] = useState<string | null>(null);

  const state = presentation ? resolveListState(raw, presentation) : null;
  const listType = state?.type ?? null;
  const [shownType, setShownType] = useState(listType);
  if (shownType !== listType) {
    // Back, Forward or a link can change the type without a tab click: the card and selection belong to the old list.
    setShownType(listType);
    setCardId(null);
    setSelected([]);
  }
  const shown = typeOf(presentation, state?.type ?? null);
  const groups = useMemo(() => groupTypes(presentation), [presentation]);
  const body = state?.type ? queryBody({ ...state, type: state.type }) : null;
  const result = useEntityPage(body);
  const page = result.status === "ready" ? result.page : null;
  const rowIds = useMemo(() => page?.items.map(item => item.id) ?? [], [page]);

  const snapshotJson = JSON.stringify(state && presentation ? listView(state, presentation, rowIds, selected)
    : pendingListView(raw));
  useViewContext(useMemo(() => JSON.parse(snapshotJson) as ViewSnapshot, [snapshotJson]));

  const statePage = state?.page ?? 1;
  useEffect(() => {
    if (!page || page.items.length > 0 || page.total === 0 || statePage <= 1) return;
    const last = pageCount(page.total);
    void setRaw({ page: last === 1 ? null : last }, { history: "replace" });
  }, [page, statePage, setRaw]);

  const changeType = useCallback((type: string) => {
    void setRaw({ type, q: null, sort: null, order: null, page: null }, { history: "push" });
    setCardId(null);
    setSelected([]);
  }, [setRaw]);

  const currentSort = state?.sort ?? null;
  const currentOrder = state?.order ?? "asc";
  const changeSort = useCallback((key: string) => {
    const next = nextSort({ type: null, q: "", page: 1, sort: currentSort, order: currentOrder }, key);
    void setRaw({ sort: next.sort, order: next.order, page: null }, { history: "push" });
  }, [currentSort, currentOrder, setRaw]);

  const changePage = useCallback((next: number) => {
    void setRaw({ page: next === 1 ? null : next }, { history: "push" });
  }, [setRaw]);

  const changeSearch = useCallback((q: string) => {
    void setRaw({ q: q || null, page: null }, { history: "replace" });
  }, [setRaw]);

  const toggle = useCallback((id: string) => {
    setSelected(current => current.includes(id) ? current.filter(item => item !== id)
      : current.length < MAX_SELECTION ? [...current, id] : current);
  }, []);

  const compare = () => {
    if (selected.length < 2 || selected.length > MAX_COMPARE) return;
    void navigate(href("compare", { ids: selected }));
  };

  return (
    <section className="flex flex-col gap-4">
      <h1 className="text-xl font-semibold">Entities</h1>
      {error && !presentation ? <p role="alert">{error}</p>
        : !presentation || !state ? <EntityLoading columns={3} />
        : !state.type || !shown ? <p>No entity types are defined yet.</p>
        : (
          <>
            <EntitySearchInput key={state.type} value={raw.q} onChange={changeSearch} plural={shown.plural} />
            <EntityTypeTabs groups={groups} value={state.type} onChange={changeType} />
            <EntityTable typeId={state.type} columns={shown.columns} result={result} sort={state.sort}
              order={state.order} onSort={changeSort} onPage={changePage} selected={selected} onToggle={toggle}
              onOpenCard={setCardId} />
            <FloatingActionBar count={selected.length} onCompare={compare} onClear={() => setSelected([])} />
            <FloatingEntityCard typeId={state.type} objectId={cardId} onClose={() => setCardId(null)} />
          </>
        )}
    </section>
  );
}
