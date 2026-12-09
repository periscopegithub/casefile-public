import {taskDraft, type AnswerOrigin, type ProposalDraft} from '../proposals/proposalDraft';
import type {AnalyticalReference} from './analyticalContracts';
import {sourcesDraft} from './AnalyticalAnswer';
import {ANSWER_CLASSES, AnswerMarkdown} from './AnswerMarkdown';
import {CitationMarker} from './CitationMarker';
import {NoEvidenceExplainer, type Explainer} from './NoEvidenceExplainer';
import {ReferenceRecord} from './ReferenceRecord';
import {citationNumbers, draftSources, evidenceReferences} from './referenceText';
import type {Run} from './runContracts';
import {SourcesUsed, useSourceLabels} from './sourceCues';

export {evidenceReferences};
type Result = NonNullable<Run['result']>;
type Citation = Result['findings'][number]['citations'][number];
function RecordText({text}: {readonly text: string}) {
  return <p className="assistant-record property-value">{text}</p>;
}
export function EvidenceAnswer({result, mode, canDraft, completed, historyOnly, explainer, origin, onPropose, onReference}: {
  readonly mode: Run['mode'];
  readonly result: Result; readonly canDraft: boolean; readonly completed: boolean; readonly historyOnly: boolean;
  readonly explainer?: Explainer | undefined; readonly origin?: AnswerOrigin | undefined;
  readonly onPropose: (draft: ProposalDraft) => void; readonly onReference: (reference: AnalyticalReference) => void;
}) {
  const references = evidenceReferences(result), numbers = citationNumbers(result);
  const indexOf = (citation: Citation) => references.findIndex(item => item.evidence_id === citation.evidence_id && item.locator === citation.locator && item.quote === citation.quote);
  const evidenceIds = [...new Set([...numbers].flatMap(([index]) => references[index]?.evidence_id ?? []))];
  const labels = useSourceLabels(evidenceIds);
  const from = origin ? {origin} : {};
  const Text = mode === 'evidence_search' ? RecordText : AnswerMarkdown;
  return <div className={`chat-evidence ${ANSWER_CLASSES}`}>
    <SourcesUsed evidenceIds={evidenceIds} />
    {result.abstained && <p className="notice compact">The evidence does not support a confident answer.</p>}
    {result.abstained && mode === 'evidence_search' && explainer && <NoEvidenceExplainer {...explainer} />}
    <Text text={result.summary} />
    {result.findings.map((finding, index) => {
      const draft = sourcesDraft(draftSources(references, numbers, finding.citations.map(indexOf)), origin);
      return <section className="chat-finding" key={index}>
        <span className="badge">{finding.kind === 'source_assertion' ? 'Source assertion' : 'Hypothesis'}</span>
        <Text text={finding.statement} />
        <div className="chat-citations">{finding.citations.map((citation, i) => {
          const position = indexOf(citation);
          const reference = references[position], number = numbers.get(position);
          return reference && number ? <CitationMarker key={i} reference={reference} number={number} sourceLabel={labels.get(reference.evidence_id)}
            onOpen={onReference} /> : null;
        })}</div>
        {completed && !historyOnly && draft && <button className="suggestion" disabled={!canDraft}
          onClick={() => onPropose(draft)}>Draft task from these sources</button>}
      </section>;
    })}
    {!!references.length && <details className="assistant-sources"><summary>Sources ({references.length})</summary>
      <p className="text-xs text-muted-foreground">Quotes and values from Ontograph data, not written by the AI</p>
      {references.map((reference, index) => <section key={reference.id}><h4>[{numbers.get(index)}] {reference.locator}</h4>
        <ReferenceRecord reference={reference} onReference={onReference} />
      </section>)}
    </details>}
    {result.alternatives.length > 0 && <section><h4>Alternative explanations</h4><ul className="list-disc pl-5">{result.alternatives.map((item, i) => <li key={i}><Text text={item} /></li>)}</ul></section>}
    {result.gaps.length > 0 && <section><h4>What remains unknown</h4><ul className="list-disc pl-5">{result.gaps.map((item, i) => <li key={i}><Text text={item} /></li>)}</ul></section>}
    {result.next_steps.length > 0 && <section className="flex flex-col gap-1.5"><h4>Suggested next steps</h4>{result.next_steps.map((step, i) =>
      historyOnly ? <Text key={i} text={step} /> : <button className="suggestion" key={i} disabled={!canDraft}
        onClick={() => onPropose({...taskDraft(step), ...from})}>Propose task: {step}</button>)}</section>}
  </div>;
}
