import { ChevronLeft, ChevronRight } from "lucide-react";
import { Button } from "./button";

export function DataTablePagination({ page, totalPages, onPageChange }: {
  readonly page: number;
  readonly totalPages: number;
  readonly onPageChange: (page: number) => void;
}) {
  return (
    <div className="flex items-center justify-between gap-2">
      <span className="text-xs text-muted-foreground">Page {page} of {totalPages}</span>
      <div className="flex items-center gap-1">
        <Button variant="outline" size="sm" aria-label="Previous Page" disabled={page <= 1}
          onClick={() => onPageChange(page - 1)}>
          <ChevronLeft className="size-4" aria-hidden="true" />
        </Button>
        <Button variant="outline" size="sm" aria-label="Next Page" disabled={page >= totalPages}
          onClick={() => onPageChange(page + 1)}>
          <ChevronRight className="size-4" aria-hidden="true" />
        </Button>
      </div>
    </div>
  );
}
