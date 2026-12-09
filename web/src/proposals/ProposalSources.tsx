import { useEffect, useId, useState } from "react";
import { Paperclip } from "lucide-react";
import { useApi } from "../api/session";
import { failureMessage, isAbort } from "../entities/entityRequests";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { Label } from "../ui/label";
import { Textarea } from "../ui/textarea";
import { sourceDocumentSchema, sourcePageSchema } from "./proposalContracts";
import type { SourceDocument, SourceItem } from "./proposalContracts";
import type { DraftProof } from "./proposalDraft";
import {
  EMPTY_PROOF, PROOF_MISSING, PROOF_REQUIRED, proofStatus, QUOTE_EMPTY, QUOTE_NOT_FOUND,
} from "./proposalPayload";
import type { ProofState } from "./proposalPayload";
import { FORM_FAILED, httpStatus, useDebounced } from "./useProposalData";

const OPEN_EMPTY: ProofState = { open: true, document: null, quote: "", missing: false };

export function useDraftProof(proof: DraftProof | undefined): ProofState {
  const api = useApi();
  const evidenceId = proof?.evidence_id ?? "";
  const quote = proof?.quote ?? "";
  const [state, setState] = useState<ProofState>(() => evidenceId ? { ...OPEN_EMPTY, quote } : EMPTY_PROOF);
  useEffect(() => {
    if (!evidenceId) return;
    const controller = new AbortController();
    api.get(`sources/${encodeURIComponent(evidenceId)}`, { signal: controller.signal }).json()
      .then(raw => {
        if (controller.signal.aborted) return;
        setState({ open: true, document: sourceDocumentSchema.parse(raw), quote, missing: false });
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted || isAbort(cause)) return;
        setState({ open: true, document: null, quote, missing: true });
      });
    return () => controller.abort();
  }, [api, evidenceId, quote]);
  return state;
}

function useSourcePage(q: string, enabled: boolean): {
  readonly items: readonly SourceItem[] | null;
  readonly error: string;
} {
  const api = useApi();
  const [state, setState] = useState<{ readonly key: string; readonly items: readonly SourceItem[]; readonly error: string }>(
    { key: "", items: [], error: "" });
  const key = enabled ? `q=${q}` : "";
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    api.get("sources", { searchParams: { q: q.trim(), page: 1, per_page: 10 }, signal: controller.signal }).json()
      .then(raw => {
        if (!controller.signal.aborted) setState({ key: `q=${q}`, items: sourcePageSchema.parse(raw).items, error: "" });
      })
      .catch(async (cause: unknown) => {
        if (controller.signal.aborted || isAbort(cause)) return;
        const error = await failureMessage(cause, FORM_FAILED);
        if (!controller.signal.aborted) setState({ key: `q=${q}`, items: [], error });
      });
    return () => controller.abort();
  }, [api, q, enabled]);
  return state.key === key ? { items: state.items, error: state.error } : { items: null, error: "" };
}

function DocumentSearch({ disabled, onChoose }: {
  readonly disabled: boolean;
  readonly onChoose: (item: SourceItem) => void;
}) {
  const [query, setQuery] = useState("");
  const q = useDebounced(query);
  const page = useSourcePage(q, true);
  return (
    <div className="flex flex-col gap-2">
      <Input aria-label="Search documents" placeholder="Search documents…" value={query} disabled={disabled}
        onChange={event => setQuery(event.target.value)} />
      {page.error && <p role="alert" className="text-sm text-destructive">{page.error}</p>}
      {page.items !== null && !page.items.length && !page.error && (
        <p className="text-sm text-muted-foreground">No documents found</p>
      )}
      {page.items !== null && page.items.length > 0 && (
        <ul aria-label="Documents" className="flex max-h-48 flex-col gap-1 overflow-y-auto">
          {page.items.map(item => (
            <li key={item.id}>
              <button type="button" aria-label={`Choose ${item.title}`} disabled={disabled}
                className="flex w-full flex-col items-start gap-0.5 rounded-md border border-border px-3 py-2 text-left hover:bg-muted"
                onClick={() => onChoose(item)}>
                <span className="text-sm font-medium text-foreground">{item.title}</span>
                <span className="text-xs text-muted-foreground">
                  {[item.kind, item.source_label, item.occurred_at.slice(0, 10)].filter(Boolean).join(" · ")}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function ProposalSources({ value, onChange, required, disabled }: {
  readonly value: ProofState;
  readonly onChange: (next: ProofState) => void;
  readonly required: boolean;
  readonly disabled: boolean;
}) {
  const api = useApi();
  const quoteId = useId();
  const messageId = useId();
  const [loadError, setLoadError] = useState("");
  const open = value.open || required;
  const status = proofStatus(value);

  if (!open) {
    return (
      <div>
        <Button type="button" variant="outline" size="sm" disabled={disabled}
          onClick={() => onChange(OPEN_EMPTY)}>
          <Paperclip aria-hidden="true" />
          Attach proof
        </Button>
      </div>
    );
  }

  const choose = (item: SourceItem) => {
    setLoadError("");
    api.get(`sources/${encodeURIComponent(item.id)}`).json()
      .then(raw => {
        const document: SourceDocument = sourceDocumentSchema.parse(raw);
        onChange({ open: true, document, quote: value.quote, missing: false });
      })
      .catch(async (cause: unknown) => {
        if (httpStatus(cause) === 404) {
          onChange({ open: true, document: null, quote: value.quote, missing: true });
          return;
        }
        setLoadError(await failureMessage(cause, FORM_FAILED));
      });
  };
  const document = value.document;
  const badQuote = status === "bad-quote";

  return (
    <section aria-label="Proof" className="flex flex-col gap-3 rounded-md border border-border p-3">
      <h3 className="text-sm font-medium text-foreground">{required ? "Proof (required)" : "Proof"}</h3>
      {required && <p className="text-sm text-muted-foreground">{PROOF_REQUIRED}</p>}
      {value.missing && <p role="alert" className="text-sm text-destructive">{PROOF_MISSING}</p>}
      {loadError && <p role="alert" className="text-sm text-destructive">{loadError}</p>}
      {document ? (
        <div className="flex flex-col gap-2">
          <div className="flex items-center justify-between gap-2">
            <p className="text-sm text-foreground">{`Document: ${document.title} (${document.source_label})`}</p>
            <Button type="button" variant="ghost" size="xs" disabled={disabled}
              onClick={() => onChange({ ...value, document: null, missing: false })}>
              Choose another document
            </Button>
          </div>
          <pre aria-label="Document text"
            className="max-h-48 overflow-y-auto rounded-md bg-muted/30 p-2 font-sans text-xs whitespace-pre-wrap text-muted-foreground">
            {document.content}
          </pre>
        </div>
      ) : (
        <DocumentSearch disabled={disabled} onChoose={choose} />
      )}
      {(document || value.quote) && (
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={quoteId}>Quote</Label>
          <Textarea id={quoteId} value={value.quote} disabled={disabled} maxLength={1500}
            aria-invalid={badQuote ? true : undefined} aria-describedby={messageId}
            onChange={event => onChange({ ...value, open: true, quote: event.target.value })} />
          {badQuote && <p id={messageId} role="alert" className="text-sm text-destructive">{QUOTE_NOT_FOUND}</p>}
          {!badQuote && document && !value.quote.trim() && (
            <p id={messageId} className="text-sm text-muted-foreground">{QUOTE_EMPTY}</p>
          )}
        </div>
      )}
      <div>
        <Button type="button" variant="ghost" size="xs" disabled={disabled}
          onClick={() => onChange(required ? OPEN_EMPTY : EMPTY_PROOF)}>
          Remove proof
        </Button>
      </div>
    </section>
  );
}
