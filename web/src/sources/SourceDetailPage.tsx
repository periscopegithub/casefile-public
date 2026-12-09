import { useMemo, useState } from "react";
import { useParams } from "react-router";
import { useViewContext } from "../copilot/viewContext";
import { ProposalDialog } from "../proposals/ProposalDialog";
import { entityDraft } from "../proposals/proposalDraft";
import type { ProposalDraft } from "../proposals/proposalDraft";
import { NotFound } from "../router/NotFound";
import { Button } from "../ui/button";
import { Skeleton } from "../ui/skeleton";
import { SourceDocumentView } from "./SourceDocumentView";
import { sourceDetailView } from "./sourcesView";
import { useSourceDocument } from "./useSources";

function SourceDetail({ evidenceId }: { readonly evidenceId: string }) {
  const result = useSourceDocument(evidenceId);
  const [draft, setDraft] = useState<ProposalDraft | null>(null);
  const { status, document } = result;
  useViewContext(useMemo(() => sourceDetailView({ status, document }, evidenceId), [status, document, evidenceId]));

  if (status === "missing") return <NotFound />;
  if (status === "loading") {
    return (
      <div className="flex flex-col gap-6" aria-busy="true" aria-label="Loading the document">
        <Skeleton className="h-4 w-48" />
        <Skeleton className="h-7 w-96" />
        <Skeleton className="h-40 w-full" />
      </div>
    );
  }
  if (status === "error" || !document) {
    return (
      <div className="flex items-center gap-3">
        <p role="alert" className="text-sm text-destructive">{result.error}</p>
        <Button type="button" variant="outline" size="sm" onClick={result.reload}>Retry</Button>
      </div>
    );
  }
  const propose = (quote: string) => {
    setDraft(entityDraft(undefined, quote ? { evidence_id: document.id, quote } : { evidence_id: document.id }));
  };
  return (
    <>
      <SourceDocumentView document={document} onPropose={propose} />
      {draft ? <ProposalDialog draft={draft} onClose={() => setDraft(null)} /> : null}
    </>
  );
}

export function SourceDetailPage() {
  const { evidenceId = "" } = useParams();
  return <SourceDetail evidenceId={evidenceId} key={evidenceId} />;
}
