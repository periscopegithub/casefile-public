import {describe, expect, it} from 'vitest';
import {citedEvidenceIds, sourcesUsedText} from './sourceCues';
import {runSchema} from './runContracts';

const evidence = (id: string, evidenceId: string) =>
  ({kind: 'evidence', id, evidence_id: evidenceId, locator: `${evidenceId} page 1`, quote: `${evidenceId} quote`});
const summary = {kind: 'summary', id: 'summary-ref', summary_id: 'balances', run_id: 'run-1', input_revision_id: 'input-1',
  result_sha256: 'a'.repeat(64), group_index: 0, group_key: '[]', measure: 'Balance', value: 12, contributing_count: 1,
  missing_count: 0, null_count: 0};
const run = (fields: Record<string, unknown>) => runSchema.parse({id: 'run-1', question: 'What links these two?',
  status: 'completed', created_at: '2026-11-25T09:00:00Z', result: null, steps: [], error: null, model: 'model-a', attempts: 1,
  ...fields});

describe('the answer source cues', () => {
  it('lists each source label once in first-citation order', () => {
    // Given the labels of an answer's citations in citation order, one source cited twice.
    // When the header line is built.
    // Then each label appears once, in the order first cited.
    expect(sourcesUsedText(['SPF', 'ICA', 'SPF'])).toBe('Sources used: SPF, ICA');
    expect(sourcesUsedText(['SPF'])).toBe('Sources used: SPF');
    // And an answer with no known label has no line.
    expect(sourcesUsedText([])).toBeNull();
  });

  it('takes the cited evidence of an answer in citation order', () => {
    // Given an analytical answer listing E1 before E2 but citing E2 first, plus a summary reference and an uncited source.
    const analytical = run({mode: 'personal', analytical_result: {label: 'AI interpretation · not a reviewed finding',
      interpretation: 'Tan travelled [[ref-e2]] and met Somchai [[ref-e1]] by the balance [[summary-ref]].',
      claims: [{interpretation: 'They met.', reference_ids: ['ref-e1', 'summary-ref']}], limitations: [], abstained: false,
      references: [evidence('ref-e1', 'E1'), evidence('ref-e2', 'E2'), summary, evidence('ref-e9', 'E9')]}});
    // When its cited evidence is taken.
    // Then only the cited evidence ids are listed, in citation-number order.
    expect(citedEvidenceIds(analytical)).toEqual(['E2', 'E1']);
    // Given an evidence-search answer whose findings cite E3 and then E4.
    const search = run({mode: 'evidence_search', result: {summary: 'Two passages.', abstained: false, alternatives: [], gaps: [],
      next_steps: [], findings: [
        {statement: 'First', kind: 'source_assertion', citations: [{evidence_id: 'E3', quote: 'Tan arrived', locator: 'line 2'}]},
        {statement: 'Second', kind: 'source_assertion', citations: [{evidence_id: 'E4', quote: 'Somchai left', locator: 'line 9'}]},
      ]}});
    // Then its citations' evidence ids are listed in order.
    expect(citedEvidenceIds(search)).toEqual(['E3', 'E4']);
    // And an answer without a result cites nothing.
    expect(citedEvidenceIds(run({mode: 'evidence_search', status: 'running'}))).toEqual([]);
  });
});
