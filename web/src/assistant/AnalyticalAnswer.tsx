import {useId, useState} from 'react';
import {taskDraft, type AnswerOrigin, type ProposalDraft} from '../proposals/proposalDraft';
import type {AnalyticalReference, AnalyticalResult} from './analyticalContracts';
import {ANSWER_CLASSES, AnswerMarkdown} from './AnswerMarkdown';
import {CitationMarker} from './CitationMarker';
import {NoEvidenceExplainer, type Explainer} from './NoEvidenceExplainer';
import {ReferenceRecord} from './ReferenceRecord';
import {citationNumbers, citedReferences, draftSources, referenceLabel, type DraftSources} from './referenceText';
import {SourcesUsed, useSourceLabels} from './sourceCues';

export function sourcesDraft(sources: DraftSources, origin: AnswerOrigin | undefined): ProposalDraft | null {
  const [evidenceId] = sources.evidenceIds;
  if (evidenceId === undefined) return null;
  return {...taskDraft(''), proof: {evidence_id: evidenceId, ...(sources.quote === undefined ? {} : {quote: sources.quote})},
    ...(origin ? {origin} : {})};
}

export function AnalyticalAnswer({result, canDraft, explainer, origin, onPropose, onReference}: {
  readonly result: AnalyticalResult; readonly canDraft: boolean;
  readonly explainer?: Explainer | undefined; readonly origin?: AnswerOrigin | undefined;
  readonly onPropose: (draft: ProposalDraft) => void; readonly onReference: (reference: AnalyticalReference) => void;
}) {
  const prefix = useId();
  const [sourcesOpen, setSourcesOpen] = useState(false);
  const references = citedReferences(result), numbers = citationNumbers(result);
  const evidenceIds = [...numbers].flatMap(([index]) => {const reference = references[index]; return reference?.kind === 'evidence' ? [reference.evidence_id] : [];});
  const labels = useSourceLabels(evidenceIds);
  const sourceLabel = (reference: AnalyticalReference) => reference.kind === 'evidence' ? labels.get(reference.evidence_id) : undefined;
  function marker(id: string) {
    const index = references.findIndex(reference => reference.id === id), reference = references[index], number = numbers.get(index);
    return reference && number ? <CitationMarker key={id} reference={reference} number={number} sourceLabel={sourceLabel(reference)} onOpen={onReference} />
      : <span key={id}>[Unavailable reference]</span>;
  }
  return <div className={`chat-analytical ${ANSWER_CLASSES}`}>
    <SourcesUsed evidenceIds={evidenceIds} />
    <section aria-label="Model interpretation" className="flex flex-col gap-2"><h4>{result.label}</h4>
      {result.abstained && (result.claims.length
        ? <p className="notice">The available sources do not support a confident interpretation.</p>
        : <p className="notice uncited">No cited claims · this response states limits or run details that have no citable reference.</p>)}
      {result.abstained && explainer && <NoEvidenceExplainer {...explainer} />}
      <AnswerMarkdown text={result.interpretation} reference={marker} />
      {result.claims.map((claim, index) => {
        const draft = sourcesDraft(draftSources(references, numbers, claim.reference_ids.map(id => references.findIndex(item => item.id === id))), origin);
        return <section className="chat-finding" key={index}><AnswerMarkdown text={claim.interpretation} reference={marker} />
          <div className="chat-citations" aria-label="Sources for this claim">{claim.reference_ids.map(marker)}</div>
          {draft && <button className="suggestion" disabled={!canDraft} onClick={() => onPropose(draft)}>Draft task from these sources</button>}
        </section>;
      })}
      {!!result.limitations.length && <section><h4>Limitations</h4><ul className="list-disc pl-5">{result.limitations.map((item, index) =>
        <li key={index}><AnswerMarkdown text={item} reference={marker} /></li>)}</ul></section>}
    </section>
    {!!references.length && <details className="assistant-sources" open={sourcesOpen} onToggle={event => setSourcesOpen(event.currentTarget.open)}>
      <summary>Sources ({references.length})</summary>
      <section aria-label="Read-only server references"><p className="text-xs text-muted-foreground">Quotes and values from Ontograph data, not written by the AI</p>
        {[...numbers].map(([index, number]) => {
          const reference = references[index];
          return reference && <section id={`${prefix}-${index}`} tabIndex={-1} key={reference.id}>
            <h4>[{number}] {referenceLabel(reference, number)}</h4>
            <ReferenceRecord reference={reference} onReference={onReference} />
          </section>;
        })}
      </section>
    </details>}
  </div>;
}
