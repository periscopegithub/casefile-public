import type {ToolCardProps} from './toolCardContract';
import {readableInput} from './toolCards';
import {referencePreview} from './referenceText';

export function GenericToolCard({input,references,unresolvedCount,outcome,refusal,onOpen}: Omit<ToolCardProps,'runtime'>) {
  return <div className="assistant-tool-card">
    {outcome==='completed'&&<p className="muted">This step's full results weren't saved; showing the request and cited sources.</p>}
    <details><summary>Recorded input</summary><pre className="property-value">{readableInput(input)}</pre></details>
    {refusal && <p className="error">{refusal}</p>}
    <p>{references.length} cited {references.length===1?'reference':'references'} · {unresolvedCount} uncited {unresolvedCount===1?'reference':'references'} not saved with this answer</p>
    {!!references.length && <ul className="assistant-step-sources">{references.map(({number,reference})=>{
      const preview=referencePreview(reference);
      return <li key={reference.id} className="assistant-record"><span className="assistant-record-tag">From the record</span>
        <p>[{number}] {preview.locator}</p><pre className="property-value">{preview.value}</pre>
        <button type="button" className="secondary" onClick={()=>onOpen(reference)}>Open source [{number}]</button></li>;
    })}</ul>}
  </div>;
}
