import {describe, expect, it, vi} from 'vitest';
import {failureActions, failureReason} from './failureReasons';
import {limitLines, searchedLines} from './NoEvidenceExplainer';

const {readFileSync} = await vi.importActual<{readonly readFileSync: (path: URL, encoding: 'utf8') => string}>('node:fs');

const reasons = [
  ['mode_unavailable', "This mode isn't available in this assistant.", ['Switch to Search evidence']],
  ['ai_unavailable', "Organisation AI isn't available right now.", ['Switch to Search evidence', 'Open AI status']],
  ['admin_stopped', 'Your AI administrator changed Organisation AI while this ran.', []],
  ['ai_paused', 'Organisation AI is paused until your AI administrator tests it.', ['Switch to Search evidence', 'Open AI status']],
  ['allowance_exhausted', "Today's AI allowance is used up.", ['Switch to Search evidence']],
  ['provider_failed', "The AI provider didn't return a usable answer.", ['Switch to Search evidence']],
  ['answer_rejected', "The answer failed Ontograph's citation checks, so it isn't shown. Try a narrower question.", []],
  ['limit_reached', 'The question needed more steps than one turn allows. Try a narrower question.', []],
  ['context_invalid', "The attached context couldn't be used.", ['Change context']],
  ['interrupted', 'The turn was interrupted before it finished.', []],
  ['access_revoked', "Your access changed while this ran. Ask a system admin about your Team's access.", []],
  ['unexpected', 'Something went wrong.', []],
] as const;
const withheld = /withh|hidden|hide|restrict|access|mark|permission|redact|clearance/i;

describe('failure reasons', () => {
  it.each(reasons)('%s names its reason and offers only its next steps', (code, text, actions) => {
    const failure = failureReason(code);
    expect([failure.reason, failure.hint].filter(Boolean).join(' ')).toBe(text);
    expect(failure.actions.map(action => failureActions[action])).toEqual(actions);
  });

  it('covers exactly the codes the server classifies', () => {
    const source = readFileSync(new URL('../../../src/harbor/chat_failures.py', import.meta.url), 'utf8');
    const literal = /^FailureCode = Literal\[([^\]]*)\]/m.exec(source)?.[1] ?? '';
    expect([...literal.matchAll(/"([a-z_]+)"/g)].map(match => match[1])).toEqual(reasons.map(([code]) => code));
  });

  it.each(['a_later_code', '', 'Unexpected', 'toString', '__proto__', 'constructor'])('shows the unknown code %j as unexpected', code => {
    expect(failureReason(code)).toEqual(failureReason('unexpected'));
  });

  it('separates the reason from its spoken next step, and never offers to send or retry', () => {
    expect(failureReason('answer_rejected')).toMatchObject({reason: "The answer failed Ontograph's citation checks, so it isn't shown.", hint: 'Try a narrower question.'});
    expect(failureReason('access_revoked')).toMatchObject({reason: 'Your access changed while this ran.', hint: "Ask a system admin about your Team's access."});
    expect(Object.values(failureActions)).toEqual(['Switch to Search evidence', 'Open AI status', 'Change context']);
    for (const label of Object.values(failureActions)) expect(label).not.toMatch(/send|retry|again|run/i);
  });
});

describe('no-evidence explainer lines', () => {
  it('counts the recorded steps by their visible label', () => {
    expect(searchedLines(['search_evidence', 'search_evidence', 'inspect_object', 'search_evidence']))
      .toEqual(['Searched evidence 3 times', 'Inspected objects 1 time']);
    expect(searchedLines(['list_summaries', 'inspect_summary', 'compare_summaries', 'contributions', 'case_timeline', 'query_objects']))
      .toEqual(['Listed summaries 1 time', 'Read summaries 1 time', 'Compared summaries 1 time', 'Read contributing rows 1 time',
        'Read timeline 1 time', 'Queried objects 1 time']);
    expect(searchedLines(['a_plugin_tool', 'a_plugin_tool'])).toEqual(['a_plugin_tool 2 times']);
  });

  it('names an evidence search step as a search and leaves out the conversation context step, which is not a search', () => {
    expect(searchedLines(['conversation_context', 'evidence_search'])).toEqual(['Searched evidence 1 time']);
    expect(searchedLines(['evidence_search', 'search_evidence'])).toEqual(['Searched evidence 2 times']);
    expect(searchedLines(['conversation_context'])).toEqual([]);
    expect(searchedLines([])).toEqual([]);
  });

  it('describes what limited the turn from its own attached objects and pinned runs, else everything the member can read', () => {
    const run = (run_id: string) => ({summary_id: 'balances', run_id});
    expect(limitLines(0, [])).toEqual(['Everything you can read']);
    expect(limitLines(1, [])).toEqual(['Limited to 1 attached object']);
    expect(limitLines(2, [])).toEqual(['Limited to 2 attached objects']);
    expect(limitLines(0, [run('r1')])).toEqual(['Limited to pinned run balances']);
    expect(limitLines(0, [run('r1'), run('r2')])).toEqual(['Limited to 2 pinned runs of balances']);
    expect(limitLines(3, [run('r1')])).toEqual(['Limited to 3 attached objects', 'Limited to pinned run balances']);
  });

  it('never says or implies that results were withheld', () => {
    const lines = [...searchedLines(['search_evidence', 'inspect_object', 'evidence_search', 'conversation_context']),
      ...limitLines(0, []), ...limitLines(2, [{summary_id: 'balances', run_id: 'r1'}])];
    expect(lines.length).toBeGreaterThan(3);
    for (const line of lines) expect(line).not.toMatch(withheld);
  });
});
