import { useCallback, useMemo } from "react";
import type { KeyboardEvent, MouseEvent, ReactNode, SyntheticEvent } from "react";
import { flexRender, getCoreRowModel, useReactTable } from "@tanstack/react-table";
import type { ColumnDef } from "@tanstack/react-table";
import { AlertCircle, ExternalLink, Network, SearchX } from "lucide-react";
import { useNavigate } from "react-router";
import { href } from "../router/routes";
import { Button } from "../ui/button";
import { Checkbox } from "../ui/checkbox";
import { DataTableColumnHeader } from "../ui/data-table-column-header";
import { DataTablePagination } from "../ui/data-table-pagination";
import { Skeleton } from "../ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ui/table";
import { Tooltip, TooltipContent, TooltipTrigger } from "../ui/tooltip";
import type { EntityRow } from "./entityContracts";
import { formatValue } from "./entityFormat";
import { MAX_SELECTION, pageCount, shownRange } from "./entityUrlState";
import type { PresentationColumn } from "./entityUrlState";
import type { EntityPageState } from "./useEntityPage";

const stop = (event: SyntheticEvent) => event.stopPropagation();

function Contained({ children, className }: { readonly children: ReactNode; readonly className?: string }) {
  return (
    <div className={className} onClick={stop} onPointerDown={stop} onPointerUp={stop} onMouseDown={stop}
      onKeyDown={stop}>
      {children}
    </div>
  );
}

function IconAction({ label, tip, onClick, children }: {
  readonly label: string; readonly tip: string; readonly onClick: () => void; readonly children: ReactNode;
}) {
  return (
    <Tooltip>
      <TooltipTrigger render={<Button variant="ghost" size="icon-sm" aria-label={label} onClick={onClick}
        className="text-muted-foreground" />}>
        {children}
      </TooltipTrigger>
      <TooltipContent>{tip}</TooltipContent>
    </Tooltip>
  );
}

export function EntityLoading({ columns }: { readonly columns: number }) {
  return (
    <div aria-busy="true" aria-label="Loading entities">
      {Array.from({ length: 5 }, (_, row) => (
        <div key={row} className="flex gap-4 px-4 py-3">
          {Array.from({ length: Math.max(columns, 1) }, (_, column) => (
            <Skeleton key={column} className="h-4"
              style={{ width: column === 0 ? "60%" : column % 2 === 0 ? "30%" : "40%" }} />
          ))}
        </div>
      ))}
    </div>
  );
}

const dataColumnId = (index: number) => `column-${index}`;

export function EntityTable({ typeId, columns, result, sort, order, onSort, onPage, selected, onToggle, onOpenCard }: {
  readonly typeId: string;
  readonly columns: readonly PresentationColumn[];
  readonly result: EntityPageState;
  readonly sort: string | null;
  readonly order: "asc" | "desc";
  readonly onSort: (key: string) => void;
  readonly onPage: (page: number) => void;
  readonly selected: readonly string[];
  readonly onToggle: (id: string) => void;
  readonly onOpenCard: (id: string) => void;
}) {
  const navigate = useNavigate();
  const openInTab = useCallback((id: string) => {
    window.open(href("entity", { typeId, objectId: id }), "_blank", "noopener");
  }, [typeId]);
  const full = selected.length >= MAX_SELECTION;

  const definitions = useMemo((): ColumnDef<EntityRow>[] => {
    const select: ColumnDef<EntityRow> = {
      id: "select",
      header: () => "",
      cell: ({ row }) => {
        const checked = selected.includes(row.original.id);
        return (
          <Contained>
            <Checkbox checked={checked} disabled={!checked && full} onCheckedChange={() => onToggle(row.original.id)}
              aria-label={`Select ${row.original.name} for comparison`} />
          </Contained>
        );
      },
    };
    const data = columns.map((column, index): ColumnDef<EntityRow> => ({
      id: dataColumnId(index),
      header: () => column.sortable
        ? <DataTableColumnHeader title={column.label} sortKey={column.property} currentSortBy={sort}
          currentSortOrder={order} onSort={onSort} />
        : column.label,
      cell: ({ row }) => {
        const cell = Object.hasOwn(row.original.cells, column.property) ? row.original.cells[column.property] : undefined;
        const content = cell
          ? <span data-source={cell.source_label} title={`Source: ${cell.source_label}`}>{formatValue(cell.value)}</span>
          : null;
        if (index !== 0) return content;
        return (
          <Tooltip>
            <TooltipTrigger render={<span />}>{content}</TooltipTrigger>
            <TooltipContent>Ctrl+click (or Cmd+click on Mac) to open in a new tab</TooltipContent>
          </Tooltip>
        );
      },
    }));
    const actions: ColumnDef<EntityRow> = {
      id: "actions",
      header: () => "",
      cell: ({ row }) => (
        <Contained className="flex items-center gap-1">
          <IconAction label={`Open ${row.original.name} in a new tab`} tip="Open in new tab"
            onClick={() => openInTab(row.original.id)}>
            <ExternalLink className="size-4" aria-hidden="true" />
          </IconAction>
          <IconAction label={`Open ${row.original.name} in Graph`} tip="Open in Graph"
            onClick={() => { void navigate(href("graph", { seed: [row.original.id] })); }}>
            <Network className="size-4" aria-hidden="true" />
          </IconAction>
        </Contained>
      ),
    };
    return [select, ...data, actions];
  }, [columns, sort, order, onSort, selected, full, onToggle, openInTab, navigate]);

  const page = result.status === "ready" ? result.page : null;
  const items = useMemo(() => page?.items ?? [], [page]);
  const table = useReactTable({
    data: items,
    columns: definitions,
    getCoreRowModel: getCoreRowModel(),
    manualSorting: true,
    manualPagination: true,
    getRowId: row => row.id,
  });

  if (result.status === "error") {
    return (
      <div className="flex flex-col items-center justify-center gap-4 rounded-md border border-border bg-card px-6 py-12">
        <AlertCircle className="size-6 text-destructive" aria-hidden="true" />
        <p role="alert" className="text-sm text-muted-foreground">{result.error}</p>
        <Button variant="outline" onClick={result.reload}>Reload</Button>
      </div>
    );
  }
  if (!page || (page.items.length === 0 && page.total > 0 && page.page > 1)) {
    return <EntityLoading columns={columns.length} />;
  }
  if (page.items.length === 0) {
    return (
      <div role="status" className="flex flex-col items-center justify-center gap-2 rounded-md border border-border bg-card px-6 py-12">
        <SearchX className="size-12 text-muted-foreground" aria-hidden="true" />
        <p className="text-sm font-semibold">No entities found</p>
      </div>
    );
  }

  const sortOf = (id: string): "ascending" | "descending" | "none" | undefined => {
    const column = columns.find((_, index) => dataColumnId(index) === id);
    if (!column?.sortable) return undefined;
    if (column.property !== sort) return "none";
    return order === "asc" ? "ascending" : "descending";
  };
  const activate = (event: MouseEvent | KeyboardEvent, id: string) => {
    if (event.ctrlKey || event.metaKey) openInTab(id);
    else onOpenCard(id);
  };
  const { start, end } = shownRange(page.page, page.items.length);

  return (
    <div className="flex flex-col gap-4">
      <div className="rounded-md border border-border bg-card">
        <Table>
          <TableHeader>
            {table.getHeaderGroups().map(group => (
              <TableRow key={group.id}>
                {group.headers.map(header => (
                  <TableHead key={header.id} aria-sort={sortOf(header.column.id)}>
                    {header.isPlaceholder ? null : flexRender(header.column.columnDef.header, header.getContext())}
                  </TableHead>
                ))}
              </TableRow>
            ))}
          </TableHeader>
          <TableBody>
            {table.getRowModel().rows.map(row => (
              <TableRow key={row.id} data-row-id={row.original.id} tabIndex={0} className="cursor-pointer"
                onClick={event => activate(event, row.original.id)}
                onKeyDown={event => {
                  if (event.key !== "Enter" || event.target !== event.currentTarget) return;
                  event.preventDefault();
                  activate(event, row.original.id);
                }}>
                {row.getVisibleCells().map(cell => (
                  <TableCell key={cell.id}>{flexRender(cell.column.columnDef.cell, cell.getContext())}</TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <div className="flex items-center justify-between">
        <span className="text-xs text-muted-foreground">Showing {start}-{end} of {page.total}</span>
        <DataTablePagination page={page.page} totalPages={pageCount(page.total)} onPageChange={onPage} />
      </div>
    </div>
  );
}
