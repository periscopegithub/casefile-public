import type {ToolCardProps} from '../../../../../web/src/assistant/toolCardContract';

export const plugin = 'harbor/tool-query-objects';
export const supportedToolVersions: string[] = ['query-objects-v1'];

function recordedSet(text: string): string {
  try { return JSON.stringify(JSON.parse(text), null, 2); } catch { return text; }
}

export function Card({runtime, input, references, unresolvedCount, outcome, refusal, onOpen}: ToolCardProps) {
  function record(reference: ToolCardProps['references'][number]['reference']) {
    switch (reference.kind) {
      case 'evidence': case 'source':
        return <><p>{reference.locator}</p>
          {reference.kind === 'source' && <p>Source row {reference.row_number}</p>}
          <pre className="property-value">{reference.quote}</pre></>;
      case 'summary':
        return <table className="assistant-tool-values"><caption>Cited calculated value</caption><tbody>
          <tr><th scope="row">Summary</th><td>{reference.summary_id}</td></tr>
          <tr><th scope="row">Run</th><td>{reference.run_id}</td></tr>
          <tr><th scope="row">Group</th><td>{reference.group_key}</td></tr>
          <tr><th scope="row">Group index</th><td>{reference.group_index}</td></tr>
          <tr><th scope="row">Measure</th><td>{reference.measure}</td></tr>
          <tr><th scope="row">Value</th><td>{reference.value ?? 'No numeric value'}</td></tr>
          <tr><th scope="row">Units</th><td>{reference.unit === 'minor_units' ? 'minor units' : reference.unit}{reference.currency && ' · ' + reference.currency}</td></tr>
          <tr><th scope="row">Contributing</th><td>{reference.contributing_count}</td></tr>
          <tr><th scope="row">Missing</th><td>{reference.missing_count}</td></tr>
          <tr><th scope="row">Null</th><td>{reference.null_count}</td></tr>
        </tbody></table>;
      case 'comparison':
        return <table className="assistant-tool-values"><caption>Cited comparison</caption><tbody>
          <tr><th scope="row">Summary</th><td>{reference.summary_id}</td></tr>
          <tr><th scope="row">Group</th><td>{reference.group_key}</td></tr>
          <tr><th scope="row">Measure</th><td>{reference.measure}</td></tr>
          <tr><th scope="row">Earlier run</th><td>{reference.earlier_run_id}</td></tr>
          <tr><th scope="row">Earlier value</th><td>{reference.earlier ?? 'No value'}</td></tr>
          <tr><th scope="row">Later run</th><td>{reference.later_run_id}</td></tr>
          <tr><th scope="row">Later value</th><td>{reference.later ?? 'No value'}</td></tr>
          <tr><th scope="row">Difference</th><td>{reference.difference ?? 'Not comparable'}</td></tr>
          <tr><th scope="row">Change</th><td>{reference.change}</td></tr>
          <tr><th scope="row">Units</th><td>{reference.unit === 'minor_units' ? 'minor units' : reference.unit}{reference.currency && ' · ' + reference.currency}</td></tr>
        </tbody></table>;
      default: {const exhaustive: never = reference; return exhaustive;}
    }
  }
  return <div className="assistant-tool-card">
    <h4>Object query request</h4>
    {outcome === 'completed' && <p className="muted">This step's full results weren't saved; showing the request and cited sources.</p>}
    <dl className="dataset-bindings" aria-label="Recorded input">
      {input.object_set && <div><dt>Object set</dt><dd><pre className="property-value">{recordedSet(input.object_set)}</pre></dd></div>}
      {input.offset !== 0 && <div><dt>Offset</dt><dd>{input.offset}</dd></div>}
    </dl>
    {refusal && <p className="error">{refusal}</p>}
    {outcome === 'failed' && !refusal && <p>Failed</p>}
    {unresolvedCount > 0 && <p>{unresolvedCount} uncited {unresolvedCount === 1 ? 'reference' : 'references'} not saved with this answer</p>}
    {references.length > 0 && <section aria-label="Cited object sources"><h5>Cited object sources ({references.length})</h5>
      <ul className="assistant-step-sources">{references.map(({number, reference}) =>
        <li key={reference.id} className="assistant-record">
          <span className="assistant-record-tag">From the record</span>
          <p>[{number}]</p>{record(reference)}
          <button type="button" className="secondary" onClick={() => onOpen(reference)}>Open source [{number}]</button>
        </li>)}</ul>
    </section>}
  </div>;
}
