import type {ComponentType} from 'react';
import {SourceCitation} from '../insights/SummarySources';
import type {SummaryCitation} from '../insights/summaryContracts';
import type {AnalyticalReference} from './analyticalContracts';
import {groupLabel,unitLabel} from './referenceText';

export type ReferenceProps={readonly reference:AnalyticalReference;readonly busy:boolean;
  readonly onReference:(reference:AnalyticalReference)=>void;readonly onDownload:(source:SummaryCitation)=>void};
function EvidenceRecord({reference,onReference}:ReferenceProps){
  if(reference.kind!=='evidence')return null;
  return <><p>{reference.locator}</p><pre className="property-value">{reference.quote}</pre>
    <button className="secondary" onClick={()=>onReference(reference)}>Open evidence · {reference.locator}</button></>;
}
function SourceRecord({reference,busy,onDownload}:ReferenceProps){
  return reference.kind==='source'?<SourceCitation source={reference} busy={busy} onDownload={onDownload}/>:null;
}
function SummaryRecord({reference}:ReferenceProps){
  if(reference.kind!=='summary')return null;
  return <><p>Summary {reference.summary_id} · run <code>{reference.run_id}</code> · input {reference.input_revision_id}</p>
    <p>Group {reference.group_index+1} · {groupLabel(reference.group_key)}</p>
    <p>{reference.measure}: <code>{reference.value===null?'No numeric value':reference.value}</code> {unitLabel(reference,reference.value)}</p>
    <p>Contributing: {reference.contributing_count} · missing: {reference.missing_count} · null: {reference.null_count}</p>
    <details><summary>Result provenance</summary><code className="dataset-digest">{reference.result_sha256}</code></details></>;
}
function ComparisonRecord({reference}:ReferenceProps){
  if(reference.kind!=='comparison')return null;
  return <><p>Summary {reference.summary_id} · {reference.change}</p><p>{groupLabel(reference.group_key)}</p>
    <p>Measure: {reference.measure}</p><dl className="dataset-bindings">
      <div><dt>From · {reference.earlier_run_id}</dt><dd><code>{reference.earlier===null?'No value':reference.earlier}</code> {unitLabel(reference,reference.earlier)}</dd></div>
      <div><dt>To · {reference.later_run_id}</dt><dd><code>{reference.later===null?'No value':reference.later}</code> {unitLabel(reference,reference.later)}</dd></div>
      <div><dt>Delta</dt><dd><code>{reference.difference===null?'Not comparable':reference.difference}</code> {unitLabel(reference,reference.difference)}</dd></div>
    </dl></>;
}
function UnknownReference({reference}:ReferenceProps){return <><p>Reference renderer unavailable. Recorded reference:</p><pre className="property-value">{JSON.stringify(reference,null,2)}</pre></>;}
export const reference:ReadonlyMap<string,ComponentType<ReferenceProps>>=new Map([
  ['evidence',EvidenceRecord],['source',SourceRecord],['summary',SummaryRecord],['comparison',ComparisonRecord],
]);
export function referenceRenderer(kind:string):ComponentType<ReferenceProps>{return reference.get(kind)??UnknownReference;}
