import { ArrowDown, ArrowUp, ChevronsUpDown } from "lucide-react";
import { Button } from "./button";

export function DataTableColumnHeader({ title, sortKey, currentSortBy, currentSortOrder, onSort }: {
  readonly title: string;
  readonly sortKey: string;
  readonly currentSortBy: string | null;
  readonly currentSortOrder: "asc" | "desc";
  readonly onSort: (key: string) => void;
}) {
  const active = sortKey === currentSortBy;
  return (
    <Button variant="ghost" size="sm" className="-ml-3 h-8" onClick={() => onSort(sortKey)}>
      {title}
      {!active ? <ChevronsUpDown data-testid="sort-icon-none" className="ml-2 size-4" aria-hidden="true" />
        : currentSortOrder === "asc"
          ? <ArrowUp data-testid="sort-icon-asc" className="ml-2 size-4" aria-hidden="true" />
          : <ArrowDown data-testid="sort-icon-desc" className="ml-2 size-4" aria-hidden="true" />}
    </Button>
  );
}
