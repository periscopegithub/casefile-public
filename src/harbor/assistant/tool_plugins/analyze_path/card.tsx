import type {ToolCardProps} from '../../../../../web/src/assistant/toolCardContract';

export const plugin = 'harbor/tool-analyze-path';
export const supportedToolVersions: string[] = ['analyze-path-v1'];
const DEFAULT_HOPS = 4;
const MOST_HOPS = 6;

export function Card({runtime, input, references, unresolvedCount, outcome, refusal, onOpen, onShowOnGraph}: ToolCardProps) {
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
          <tr><th scope="row">Measure</th><td>{reference.measure}</td></tr>
          <tr><th scope="row">Value</th><td>{reference.value ?? 'No numeric value'}</td></tr>
        </tbody></table>;
      case 'comparison':
        return <table className="assistant-tool-values"><caption>Cited comparison</caption><tbody>
          <tr><th scope="row">Summary</th><td>{reference.summary_id}</td></tr>
          <tr><th scope="row">Measure</th><td>{reference.measure}</td></tr>
          <tr><th scope="row">Change</th><td>{reference.change}</td></tr>
        </tbody></table>;
      default: {const exhaustive: never = reference; return exhaustive;}
    }
  }
  const hops = input.max_hops || DEFAULT_HOPS;
  const view = input.object_id && input.other_object_id && input.object_id !== input.other_object_id && hops <= MOST_HOPS
    ? {kind: 'path', source: input.object_id, target: input.other_object_id, maxHops: hops, followDirection: input.follow_direction} : null;
  const sourced = outcome === 'completed' && refusal === null && references.length + unresolvedCount > 0;
  const offer = onShowOnGraph && view && sourced ? {show: onShowOnGraph, view} : null;
  return <div className="assistant-tool-card">
    <h4>Path analysis request</h4>
    {outcome === 'completed' && <p className="muted">This step's full results weren't saved; showing the request and cited sources.</p>}
    <p>Looked for a path between two objects.</p>
    <dl className="dataset-bindings" aria-label="Recorded input">
      {input.object_id && <div><dt>From object</dt><dd><code>{input.object_id}</code></dd></div>}
      {input.other_object_id && <div><dt>To object</dt><dd><code>{input.other_object_id}</code></dd></div>}
      <div><dt>Most links</dt><dd>{input.max_hops ? String(input.max_hops) : `${DEFAULT_HOPS} (default)`}</dd></div>
      <div><dt>Link direction</dt><dd>{input.follow_direction ? 'Followed' : 'Ignored'}</dd></div>
      {input.offset !== 0 && <div><dt>Offset</dt><dd>{input.offset}</dd></div>}
    </dl>
    {offer && <button type="button" className="secondary" onClick={() => offer.show(offer.view)}>Find path on graph</button>}
    {refusal && <p className="error">{refusal}</p>}
    {outcome === 'failed' && !refusal && <p>Failed</p>}
    {unresolvedCount > 0 && <p>{unresolvedCount} uncited {unresolvedCount === 1 ? 'reference' : 'references'} not saved with this answer</p>}
    {references.length > 0 && <section aria-label="Cited path evidence"><h5>Cited path evidence ({references.length})</h5>
      <ul className="assistant-step-sources">{references.map(({number, reference}) =>
        <li key={reference.id} className="assistant-record">
          <span className="assistant-record-tag">From the record</span>
          <p>[{number}]</p>{record(reference)}
          <button type="button" className="secondary" onClick={() => onOpen(reference)}>Open source [{number}]</button>
        </li>)}</ul>
    </section>}
  </div>;
}
