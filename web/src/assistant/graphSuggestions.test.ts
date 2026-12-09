import {describe, expect, it} from 'vitest';
import {analyticalTrace} from './analyticalTestFixtures';
import {analyticalTraceSchema, type AnalyticalTrace} from './analyticalTrace';
import {graphSuggestion, graphSuggestions, graphViewLabel} from './graphSuggestions';

const blank = {query: '', object_id: '', summary_id: '', run_id: '', other_run_id: '', group_index: 0, measure: '', offset: 0};
let sequence = 0;
function step(call: Record<string, unknown>, extra: Record<string, unknown> = {}) {
  sequence += 1;
  return {sequence, output_sha256: 'c'.repeat(64), reference_ids: ['ref-' + sequence], tool_version: 'v1', outcome: 'completed',
    plugin: null, refusal: null, call: {...blank, ...call}, ...extra};
}
function trace(...tools: ReturnType<typeof step>[]): AnalyticalTrace {
  return analyticalTraceSchema.parse({...analyticalTrace, tools});
}
const path = (extra: Record<string, unknown> = {}) => ({tool: 'analyze_path', object_id: 'A', other_object_id: 'B', ...extra});
const compare = {tool: 'compare_objects', object_id: 'A', other_object_id: 'B'};
const objects = (ids: readonly string[]) => ({tool: 'suggest_graph_view', object_ids: ids});

describe('graph suggestions from recorded tool steps', () => {
  it('turns each graph tool call into its graph view', () => {
    expect(graphSuggestions(trace(step(path({max_hops: 3, follow_direction: true})), step(compare), step(objects(['A', 'B', 'C']))))).toEqual([
      {kind: 'path', source: 'A', target: 'B', maxHops: 3, followDirection: true},
      {kind: 'compare', left: 'A', right: 'B'},
      {kind: 'objects', ids: ['A', 'B', 'C']},
    ]);
  });

  it('uses four hops and ignores link direction when the call left them at their defaults', () => {
    expect(graphSuggestions(trace(step(path())))).toEqual([{kind: 'path', source: 'A', target: 'B', maxHops: 4, followDirection: false}]);
  });

  it.each([
    ['started', {outcome: 'started'}],
    ['failed', {outcome: 'failed'}],
    ['refused', {outcome: 'failed', refusal: 'Scope denied'}],
    ['refused but recorded complete', {refusal: 'Scope denied'}],
    ['without references', {reference_ids: []}],
  ])('offers nothing for a %s step', (_label, extra) => {
    for (const call of [path(), compare, objects(['A'])]) expect(graphSuggestions(trace(step(call, extra)))).toEqual([]);
  });

  it('offers nothing for other tools or for a view the graph would refuse', () => {
    const refused = [
      {tool: 'search_evidence', query: 'balance'}, {tool: 'inspect_object', object_id: 'A'}, {tool: 'query_objects', object_set: '{}'},
      {tool: 'a_later_tool', object_id: 'A', other_object_id: 'B', object_ids: ['A']},
      path({other_object_id: ''}), path({object_id: ''}), path({other_object_id: 'A'}), path({max_hops: 7}),
      {...compare, other_object_id: ''}, {...compare, other_object_id: 'A'},
      objects([]), objects(['A', 'A']), objects(Array.from({length: 11}, (_, index) => `O${index}`)),
    ];
    expect(graphSuggestions(trace(...refused.map(call => step(call))))).toEqual([]);
    expect(graphSuggestions(trace(step(objects(Array.from({length: 10}, (_, index) => `O${index}`)))))).toHaveLength(1);
  });

  it('removes repeated views and keeps the order of the steps', () => {
    const views = graphSuggestions(trace(step(objects(['B'])), step(compare), step(objects(['B'])), step(path()), step(compare),
      step(path({max_hops: 4})), step(path({follow_direction: true}))));
    expect(views).toEqual([
      {kind: 'objects', ids: ['B']},
      {kind: 'compare', left: 'A', right: 'B'},
      {kind: 'path', source: 'A', target: 'B', maxHops: 4, followDirection: false},
      {kind: 'path', source: 'A', target: 'B', maxHops: 4, followDirection: true},
    ]);
  });

  it('offers nothing before a trace has loaded or for a trace without graph tools', () => {
    expect(graphSuggestions(null)).toEqual([]);
    expect(graphSuggestions(analyticalTrace)).toEqual([]);
  });

  it('reads one step the same way', () => {
    const [first] = trace(step(compare)).tools;
    if (!first) throw new Error('Missing step');
    expect(graphSuggestion(first)).toEqual({kind: 'compare', left: 'A', right: 'B'});
    expect(graphSuggestion({...first, refusal: 'Scope denied'})).toBeNull();
  });

  it('labels each view with the words its button uses', () => {
    expect(graphViewLabel({kind: 'path', source: 'A', target: 'B', maxHops: 4, followDirection: false})).toBe('Find path on graph');
    expect(graphViewLabel({kind: 'compare', left: 'A', right: 'B'})).toBe('Compare these two on graph');
    expect(graphViewLabel({kind: 'objects', ids: ['A', 'B', 'C']})).toBe('Show 3 objects on graph');
    expect(graphViewLabel({kind: 'objects', ids: ['A']})).toBe('Show 1 object on graph');
  });
});
