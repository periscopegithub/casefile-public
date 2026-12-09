import type {AnalyticalContext} from './analyticalContracts';
import type {NextSteps} from './failureReasons';
import {stepRegistry} from './toolCards';

export type Explainer = {
  readonly tools: readonly string[]; readonly objects: number; readonly runs: Readonly<AnalyticalContext['runs']>;
  readonly next?: NextSteps | undefined;
};

// Evidence search records its search as evidence_search, beside a conversation_context step that searches nothing.
const aliases: ReadonlyMap<string, string> = new Map([['evidence_search', 'search_evidence']]);
export function searchedLines(tools: readonly string[]): string[] {
  const counts = new Map<string, number>();
  for (const tool of tools.filter(name => name !== 'conversation_context')) {
    const label = stepRegistry.get(aliases.get(tool) ?? tool)?.label ?? tool;
    counts.set(label, (counts.get(label) ?? 0) + 1);
  }
  return [...counts].map(([label, count]) => `${label} ${count} ${count === 1 ? 'time' : 'times'}`);
}
export function limitLines(objects: number, runs: Explainer['runs']): string[] {
  const lines = objects ? [`Limited to ${objects} attached ${objects === 1 ? 'object' : 'objects'}`] : [];
  const [run] = runs;
  if (run) lines.push(runs.length === 1 ? `Limited to pinned run ${run.summary_id}` : `Limited to ${runs.length} pinned runs of ${run.summary_id}`);
  return lines.length ? lines : ['Everything you can read'];
}

export function NoEvidenceExplainer({tools, objects, runs, next}: Explainer) {
  const searched = searchedLines(tools);
  const remove = next && next.attached > 0, ask = next && next.mode === 'evidence_search' && next.aiReady;
  return <div className="assistant-no-evidence">
    <dl>
      {searched.length > 0 && <><dt>What was searched</dt>{searched.map(line => <dd key={line}>{line}</dd>)}</>}
      <dt>What limited it</dt>{limitLines(objects, runs).map(line => <dd key={line}>{line}</dd>)}
    </dl>
    {next && (remove || ask) && <div className="assistant-next-steps mt-3 flex flex-wrap gap-2">
      {remove && <button type="button" className="secondary" disabled={next.locked} onClick={next.onRemoveObjects}>Remove attached objects</button>}
      {ask && <button type="button" className="secondary" disabled={next.locked} onClick={next.onTryAskAI}>Try Ask AI</button>}
    </div>}
  </div>;
}
