import {describe, expect, it} from 'vitest';
import type {AnalyticalReference, AnalyticalResult} from './analyticalContracts';
import type {Run} from './runContracts';
import {citationNumber, citationNumbers, citedReferences, evidenceReferences, referenceLabel} from './referenceText';

const evidence = (id: string): AnalyticalReference => ({kind: 'evidence', id, evidence_id: `E-${id}`, locator: `${id} locator`, quote: `${id} quote`});
const citation = (evidenceId: string) => ({evidence_id: evidenceId, locator: `${evidenceId} lines`, quote: `${evidenceId} quote`});
const search: NonNullable<Run['result']> = {summary: 'Two transfers.', abstained: false, alternatives: [], gaps: [], next_steps: [], findings: [
  {statement: 'First finding', kind: 'source_assertion', citations: [citation('E3'), citation('E1'), citation('E3')]},
  {statement: 'Second finding', kind: 'hypothesis', citations: [citation('E1'), citation('E2')]},
]};
const analytical: AnalyticalResult = {label: 'AI interpretation · not a reviewed finding', abstained: false, next_steps: [],
  interpretation: 'Opening [[opening]], again [[opening]] and an unknown [[not-a-reference]].',
  claims: [
    {interpretation: 'First claim [[inline]].', reference_ids: ['listed', 'inline', 'opening']},
    {interpretation: 'Second claim.', reference_ids: ['later']},
  ],
  limitations: ['Limited by [[limit]].'],
  references: ['limit', 'listed', 'inline', 'opening', 'later', 'uncited'].map(evidence)};

describe('citation numbers', () => {
  it('label a saved source tab with the number its citation shows, falling back to its position', () => {
    expect(citationNumber({analytical_result: analytical, result: null}, 3)).toBe(1);
    expect(citationNumber({analytical_result: null, result: search}, 1)).toBe(2);
    expect(citationNumber(undefined, 4)).toBe(5);
    expect(citationNumber({analytical_result: null, result: null}, 0)).toBe(1);
  });
  it('number evidence-search citations by first appearance: findings in order, then citations in order', () => {
    expect(evidenceReferences(search).map(reference => reference.evidence_id)).toEqual(['E3', 'E1', 'E2']);
    expect(citationNumbers(search)).toEqual(new Map([[0, 1], [1, 2], [2, 3]]));
  });
  it('number Organisation AI references by the interpretation, then each claim inline before its reference ids, then the limitations', () => {
    const cited = citedReferences(analytical), numbers = citationNumbers(analytical);
    expect([...numbers].map(([index, number]) => [cited[index]?.id, number]))
      .toEqual([['opening', 1], ['inline', 2], ['listed', 3], ['later', 4], ['limit', 5]]);
  });
  it('give no number to a reference that is never cited, and an unknown marker takes none', () => {
    const cited = citedReferences(analytical), numbers = citationNumbers(analytical);
    expect([...numbers.keys()].map(index => cited[index]?.id)).not.toContain('uncited');
    expect([...numbers.values()]).toEqual([1, 2, 3, 4, 5]);
    expect(citationNumbers({...analytical, interpretation: '', claims: [], limitations: []})).toEqual(new Map());
  });
  it('keep referenceIndex as the cited-array index, so a saved source tab opens the same reference', () => {
    expect(citedReferences(analytical).map(reference => reference.id)).toEqual(['limit', 'listed', 'inline', 'opening', 'later']);
    expect(citationNumbers(analytical).get(3)).toBe(1);
    expect(citedReferences(analytical)[3]?.id).toBe('opening');
  });
  it('label a reference with its citation number, not its array index', () => {
    expect(referenceLabel(evidence('opening'), 1)).toBe('Reference 1 · Evidence · opening locator');
  });
});
