import { Link } from "react-router";
import { href } from "../router/routes";
import { Button } from "../ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ui/table";
import { dateText, KIND_LABELS, SOURCES_PAGE_SIZE } from "./sourcesContracts";
import type { SourcePage } from "./sourcesContracts";

export function SourceTable({ page, q, onPage }: {
  readonly page: SourcePage;
  readonly q: string;
  readonly onPage: (page: number) => void;
}) {
  if (page.total === 0) {
    return (
      <p className="rounded-lg border border-border bg-card px-4 py-6 text-sm text-muted-foreground">
        {q.trim() ? `No documents match “${q}”.` : "No documents you can read yet."}
      </p>
    );
  }
  const pages = Math.max(1, Math.ceil(page.total / SOURCES_PAGE_SIZE));
  const documents = page.total === 1 ? "1 document" : `${page.total} documents`;
  return (
    <div className="flex flex-col gap-3">
      <div className="rounded-lg border border-border bg-card">
        <Table aria-label="Source documents">
          <TableHeader>
            <TableRow>
              <TableHead>Title</TableHead>
              <TableHead>Kind</TableHead>
              <TableHead>Date</TableHead>
              <TableHead>Source</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {page.items.map(item => (
              <TableRow key={item.id}>
                <TableCell className="max-w-[560px] truncate">
                  <Link to={href("source", { evidenceId: item.id })}
                    className="font-medium text-foreground underline-offset-4 hover:underline">
                    {item.title}
                  </Link>
                </TableCell>
                <TableCell className="text-muted-foreground">{KIND_LABELS[item.kind]}</TableCell>
                <TableCell className="font-mono text-xs text-muted-foreground">{dateText(item.occurred_at)}</TableCell>
                <TableCell className="text-muted-foreground">{item.source_label}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <div className="flex items-center justify-between gap-4 text-sm text-muted-foreground">
        <p>{`Page ${page.page} of ${pages} · ${documents}`}</p>
        <div className="flex gap-2">
          <Button type="button" variant="outline" size="sm" disabled={page.page <= 1}
            onClick={() => onPage(page.page - 1)}>Previous page</Button>
          <Button type="button" variant="outline" size="sm" disabled={page.page >= pages}
            onClick={() => onPage(page.page + 1)}>Next page</Button>
        </div>
      </div>
    </div>
  );
}
