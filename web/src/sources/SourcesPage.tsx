import { useEffect, useMemo, useRef, useState } from "react";
import { Search } from "lucide-react";
import { useQueryStates } from "nuqs";
import { useViewContext } from "../copilot/viewContext";
import { MAX_QUERY } from "../entities/entityUrlState";
import { useDebounced } from "../proposals/useProposalData";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { SourceTable } from "./SourceTable";
import { SOURCES_URL_OPTIONS, sourcesParsers } from "./sourcesUrl";
import { sourcesView } from "./sourcesView";
import { useSourcePage } from "./useSources";

export function SourcesPage() {
  const [{ q, page }, setUrl] = useQueryStates(sourcesParsers, SOURCES_URL_OPTIONS);
  const [text, setText] = useState(q);
  const [shownQ, setShownQ] = useState(q);
  const settled = useDebounced(text);
  const written = useRef(settled);
  if (q !== shownQ) {
    // Back, Forward or a link changed the query: the box follows the URL, but never undoes its own newer keystrokes.
    setShownQ(q);
    if (q !== written.current) setText(q);
  }
  useEffect(() => {
    if (written.current === settled) return;
    written.current = settled;
    if (settled !== q) void setUrl({ q: settled || null, page: null }, { history: "replace" });
  }, [settled, q, setUrl]);

  const result = useSourcePage(q, page);
  useViewContext(useMemo(() => sourcesView(q, page), [q, page]));
  const changePage = (next: number) => { void setUrl({ page: next === 1 ? null : next }); };

  return (
    <section className="flex flex-col gap-6">
      <header className="flex flex-col gap-1">
        <h1 className="text-xl font-semibold">Sources</h1>
        <p className="text-sm text-muted-foreground">
          Documents you can read, newest first. Search matches titles and text.
        </p>
      </header>
      <div className="relative w-[420px]">
        <Search className="absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
        <Input type="search" aria-label="Search documents" placeholder="Search titles and text…" maxLength={MAX_QUERY}
          value={text} onChange={event => setText(event.target.value)} className="bg-card pl-9" />
      </div>
      {result.status === "loading" ? (
        <p role="status" className="text-sm text-muted-foreground">Loading source documents…</p>
      ) : result.status === "error" || !result.page ? (
        <div className="flex items-center gap-3">
          <p role="alert" className="text-sm text-destructive">{result.error}</p>
          <Button type="button" variant="outline" size="sm" onClick={result.reload}>Retry</Button>
        </div>
      ) : (
        <SourceTable page={result.page} q={q} onPage={changePage} />
      )}
    </section>
  );
}
