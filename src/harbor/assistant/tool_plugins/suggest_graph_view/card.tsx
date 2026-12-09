import type {ToolCardProps} from '../../../../../web/src/assistant/toolCardContract';

export const plugin = 'harbor/tool-suggest-graph-view';
export const supportedToolVersions: string[] = ['suggest-graph-view-v1'];
const MOST_OBJECTS = 10;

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
  const ids = input.object_ids, count = `${ids.length} ${ids.length === 1 ? 'object' : 'objects'}`;
  const view = ids.length >= 1 && ids.length <= MOST_OBJECTS && new Set(ids).size === ids.length ? {kind: 'objects', ids} : null;
  const sourced = outcome === 'completed' && refusal === null && references.length + unresolvedCount > 0;
  const offer = onShowOnGraph && view && sourced ? {show: onShowOnGraph, view} : null;
  return <div className="assistant-tool-card">
    <h4>Suggested graph view</h4>
    {outcome === 'completed' && <p className="muted">This step's full results weren't saved; showing the request and cited sources.</p>}
    <p>{`Suggested ${count} to show together.`}</p>
    <dl className="dataset-bindings" aria-label="Recorded input">
      {input.object_ids.length > 0 && <div><dt>Objects</dt><dd><ul>
        {input.object_ids.map((id, index) => <li key={index}><code>{id}</code></li>)}
      </ul></dd></div>}
      {input.offset !== 0 && <div><dt>Offset</dt><dd>{input.offset}</dd></div>}
    </dl>
    {offer && <button type="button" className="secondary" onClick={() => offer.show(offer.view)}>{`Show ${count} on graph`}</button>}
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
