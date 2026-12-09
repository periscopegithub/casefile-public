import { useRef, useState } from "react";
import type { ReactNode } from "react";
import { Download, FilePlus } from "lucide-react";
import { Link } from "react-router";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { filenameFrom, saveBlob } from "../dashboard/download";
import { href } from "../router/routes";
import { Button } from "../ui/button";
import { dateText, downloadName, KIND_LABELS, SEED_EXPORT_SENTENCE, SEED_EXPORT_SOURCE } from "./sourcesContracts";
import type { SourceDetail } from "./sourcesContracts";

function selectedQuote(text: HTMLElement | null): string {
  const selection = window.getSelection();
  if (!text || !selection || selection.isCollapsed || selection.rangeCount === 0) return "";
  for (let index = 0; index < selection.rangeCount; index += 1) {
    if (!text.contains(selection.getRangeAt(index).commonAncestorContainer)) return "";
  }
  const quote = selection.toString();
  return quote.trim() ? quote : "";
}

function Detail({ term, children }: { readonly term: string; readonly children: ReactNode }) {
  return (
    <>
      <dt className="text-muted-foreground">{term}</dt>
      <dd className="min-w-0 text-foreground">{children}</dd>
    </>
  );
}

export function SourceDocumentView({ document, onPropose }: {
  readonly document: SourceDetail;
  readonly onPropose: (quote: string) => void;
}) {
  const api = useApi();
  const text = useRef<HTMLPreElement>(null);
  const pressed = useRef<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const download = () => {
    if (busy) return;
    setBusy(true);
    setError("");
    void (async () => {
      try {
        const response = await api.get(`evidence/${encodeURIComponent(document.id)}/download`);
        const name = filenameFrom(response.headers.get("Content-Disposition"), downloadName(document));
        saveBlob(await response.blob(), name);
      } catch (cause: unknown) {
        setError(await errorMessage(cause));
      } finally {
        setBusy(false);
      }
    })();
  };

  const propose = () => {
    // The pointer press already read the selection; a keyboard press reads it now.
    const quote = pressed.current ?? selectedQuote(text.current);
    pressed.current = null;
    onPropose(quote);
  };

  return (
    <article className="flex flex-col gap-6">
      <nav aria-label="Breadcrumb" className="flex items-center gap-2 text-sm text-muted-foreground">
        <Link to={href("sources")} className="underline-offset-4 hover:text-foreground hover:underline">Sources</Link>
        <span aria-hidden="true">›</span>
        <span aria-current="page" className="truncate text-foreground">{document.title}</span>
      </nav>
      <h1 className="text-xl font-semibold">{document.title}</h1>
      <dl aria-label="Document details"
        className="grid grid-cols-[140px_minmax(0,1fr)] gap-x-4 gap-y-2 rounded-lg border border-border bg-card p-4 text-sm">
        <Detail term="Source">
          <span>{document.source_label}</span>
          {document.data_source_id === SEED_EXPORT_SOURCE ? (
            <p className="mt-1 text-xs text-muted-foreground">{SEED_EXPORT_SENTENCE}</p>
          ) : null}
        </Detail>
        <Detail term="Date">{dateText(document.occurred_at)}</Detail>
        <Detail term="Kind">{KIND_LABELS[document.kind]}</Detail>
        <Detail term="Locator">{document.locator}</Detail>
        <Detail term="Version">{String(document.version)}</Detail>
        <Detail term="SHA-256"><span className="font-mono text-xs break-all">{document.sha256}</span></Detail>
      </dl>
      <div className="flex flex-col gap-2">
        <div className="flex items-center gap-3">
          <Button type="button" variant="outline" disabled={busy} onClick={download}>
            <Download aria-hidden="true" />
            {busy ? "Downloading…" : "Download"}
          </Button>
          <Button type="button" onClick={propose}
            onPointerDown={() => { pressed.current = selectedQuote(text.current); }}
            onMouseDown={event => event.preventDefault()}>
            <FilePlus aria-hidden="true" />
            Propose new entity from this source
          </Button>
          <p className="text-xs text-muted-foreground">Select a passage first to quote it.</p>
        </div>
        {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
      </div>
      <pre ref={text} aria-label="Document text"
        className="max-h-[60vh] overflow-y-auto rounded-lg border border-border bg-card p-4 font-mono text-sm whitespace-pre-wrap text-foreground">
        {document.content}
      </pre>
    </article>
  );
}
