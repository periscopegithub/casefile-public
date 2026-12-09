import {isValidElement, type ReactElement} from 'react';
import {renderToReadableStream, renderToStaticMarkup} from 'react-dom/server';
import {expect, test} from 'vitest';
import type {AnswerOrigin, ProposalDraft} from '../proposals/proposalDraft';
import {withSession} from './analyticalTestFixtures';
import {EvidenceAnswer} from './EvidenceAnswer';
import type {NextSteps} from './failureReasons';
import type {Explainer} from './NoEvidenceExplainer';
import {citationNumbers, draftSources, evidenceReferences} from './referenceText';
import {answerRenderer} from './registry';
import type {Run} from './runContracts';

const excerpt = '<redacted>\n*approved* by J_Smith_\n[x](https://example.test/source)';
const result = {
  summary: excerpt, abstained: false,
  findings: [{statement: excerpt, kind: 'source_assertion' as const, citations: [
    {evidence_id: 'E1', locator: 'lines 1–3', quote: excerpt},
  ]}],
  alternatives: [excerpt], gaps: [excerpt], next_steps: [excerpt],
};
function answer(mode: Run['mode'], historyOnly = true) {
  const run: Run = {id: 'r1', question: 'Find source assertions', status: 'completed', mode,
    created_at: '2026-10-12T00:00:00Z', error: null, model: '', prompt_version: '', attempts: 0, steps: [],
    result: mode === 'live' ? {...result, summary: '*approved* by J_Smith_\n\n[x](https://example.test/source)'} : result};
  const Answer = answerRenderer(mode);
  return withSession(<Answer run={run} historyOnly={historyOnly} canDraft={false} onReference={() => {}} onPropose={() => {}} />);
}

test('evidence-search answer fields preserve literal text and line breaks in record styling', () => {
  const html = renderToStaticMarkup(answer('evidence_search'));
  const escaped = '&lt;redacted&gt;\n*approved* by J_Smith_\n[x](https://example.test/source)';
  expect(html.split(escaped)).toHaveLength(7); // Five answer fields and the source quote.
  expect(html.match(/class="assistant-record property-value"/g)).toHaveLength(5);
  expect(html).not.toContain('<em>');
  expect(html).not.toContain('href=');
  expect(html).toContain('class="assistant-citation"');
  expect(html).toContain('Sources (1)');
});

test('legacy Live AI still renders model-written Markdown through the answer registry', async () => {
  const stream = await renderToReadableStream(answer('live'));
  await stream.allReady;
  const html = await new Response(stream).text();
  expect(html).toContain('<em>approved</em>');
  expect(html).toContain('J_Smith_');
  expect(html).toContain('href="https://example.test/source"');
  expect(html).toContain('rel="noopener noreferrer"');
  expect(html).not.toContain('class="assistant-record property-value"');
});

const transfers: NonNullable<Run['result']> = {summary: 'Two transfers reached Harbor Freight.', abstained: false,
  alternatives: [], gaps: [], next_steps: [], findings: [{statement: 'Two transfers.', kind: 'source_assertion', citations: [
    {evidence_id: 'ev-1', locator: 'Ledger line 4', quote: 'Transfer to Harbor Freight 4,000'},
    {evidence_id: 'ev-2', locator: 'Ledger line 9', quote: 'Transfer to Harbor Freight 2,500'}]}]};
const nothingFound: NonNullable<Run['result']> = {summary: 'No matching nonblank source excerpts found. No AI inference performed.', abstained: true,
  findings: [], alternatives: [], gaps: ['These excerpts require human interpretation.'], next_steps: []};
const abstention = '<p class="notice compact">The evidence does not support a confident answer.</p>';
const next: NextSteps = {locked: false, mode: 'evidence_search', aiReady: true, attached: 2, onSwitchToEvidence: () => {}, onOpenStatus: () => {},
  onChangeContext: () => {}, onRemoveObjects: () => {}, onTryAskAI: () => {}};
function explained(explainer: Explainer, mode: Run['mode'] = 'evidence_search', result: NonNullable<Run['result']> = nothingFound) {
  return renderToStaticMarkup(withSession(<EvidenceAnswer mode={mode} result={result} explainer={explainer} canDraft={false} completed historyOnly={false}
    onReference={() => {}} onPropose={() => {}} />));
}
const explainerButtons = (html: string) => [.../<div class="assistant-no-evidence">[\s\S]*?<\/dl>([\s\S]*?)<\/div>(?:<\/div>)?<p class="assistant-record/.exec(html)?.[1]
  ?.matchAll(/<button\b([^>]*)>([^<]*)<\/button>/g) ?? []].map(([, attributes = '', label]) => ({label, disabled: attributes.includes('disabled=""')}));

test('an abstained evidence search says what was searched and what limited it, right under the unchanged abstention sentence', () => {
  const html = explained({tools: ['conversation_context', 'evidence_search'], objects: 2, runs: []});
  expect(html).toContain(`${abstention}<div class="assistant-no-evidence"><dl><dt>What was searched</dt><dd>Searched evidence 1 time</dd>`
    + '<dt>What limited it</dt><dd>Limited to 2 attached objects</dd></dl>');
  expect(html.indexOf('assistant-no-evidence')).toBeLessThan(html.indexOf('No matching nonblank source excerpts found.'));
  expect(html).not.toMatch(/withh|hidden|restrict|access|permission|redact/i);
});

test('the explainer leaves out the searched line when no step was recorded, and names an everything-readable or single-object scope', () => {
  expect(explained({tools: [], objects: 0, runs: []})).toContain(`${abstention}<div class="assistant-no-evidence"><dl><dt>What limited it</dt><dd>Everything you can read</dd></dl>`);
  expect(explained({tools: ['conversation_context'], objects: 1, runs: []}))
    .toContain('<div class="assistant-no-evidence"><dl><dt>What limited it</dt><dd>Limited to 1 attached object</dd></dl>');
});

test('the explainer offers Remove attached objects while chips exist and Try Ask AI in Search evidence with AI ready, and nothing without next steps', () => {
  const steps = (overrides: Partial<NextSteps>) => explainerButtons(explained({tools: ['evidence_search'], objects: 2, runs: [], next: {...next, ...overrides}}));
  expect(steps({})).toEqual([{label: 'Remove attached objects', disabled: false}, {label: 'Try Ask AI', disabled: false}]);
  expect(steps({attached: 0})).toEqual([{label: 'Try Ask AI', disabled: false}]);
  expect(steps({aiReady: false})).toEqual([{label: 'Remove attached objects', disabled: false}]);
  expect(steps({mode: 'personal'})).toEqual([{label: 'Remove attached objects', disabled: false}]);
  expect(steps({locked: true})).toEqual([{label: 'Remove attached objects', disabled: true}, {label: 'Try Ask AI', disabled: true}]);
  expect(steps({attached: 0, aiReady: false})).toEqual([]);
  expect(explainerButtons(explained({tools: ['evidence_search'], objects: 2, runs: []}))).toEqual([]);
});

test('the explainer appears only on an abstained evidence search, through the registry as well', () => {
  const explainer: Explainer = {tools: ['evidence_search'], objects: 0, runs: []};
  expect(explained(explainer, 'evidence_search', transfers)).not.toContain('assistant-no-evidence');
  expect(explained(explainer, 'live')).not.toContain('assistant-no-evidence');
  expect(explained(explainer, 'live')).toContain('The evidence does not support a confident answer.');
  const run: Run = {id: 'r3', question: 'zzzz unlikely phrase qqq', status: 'completed', mode: 'evidence_search', created_at: '2026-10-12T00:00:00Z',
    error: null, model: '', prompt_version: '', attempts: 1, steps: [{tool: 'evidence_search', summary: 'Bounded lexical evidence retrieval', evidence_ids: []}], result: nothingFound};
  const Answer = answerRenderer('evidence_search');
  const html = renderToStaticMarkup(withSession(<Answer run={run} explainer={explainer} historyOnly={false} canDraft={false}
    onReference={() => {}} onPropose={() => {}} />));
  expect(html).toContain(`${abstention}<div class="assistant-no-evidence"><dl><dt>What was searched</dt><dd>Searched evidence 1 time</dd>`);
  expect(renderToStaticMarkup(withSession(<Answer run={run} historyOnly={false} canDraft={false}
    onReference={() => {}} onPropose={() => {}} />))).not.toContain('assistant-no-evidence');
});

const origin: AnswerOrigin = {kind: 'assistant', conversation_id: 'conversation-7', turn_id: 'turn-9', sequence: 2};
const cited = (evidence_id: string, locator: string, quote: string) => ({evidence_id, locator, quote});
const line4 = cited('ev-1', 'Ledger line 4', 'Transfer to Harbor Freight 4,000');
const line9 = cited('ev-2', 'Ledger line 9', 'Transfer to Harbor Freight 2,500');
const page1 = cited('ev-3', 'Ledger page 1', 'March ledger, Harbor Freight account');
// Line 9 is cited first, so it is [1]: the second finding cites it last but drafts it first.
const invoices: NonNullable<Run['result']> = {summary: 'Two transfers reached Harbor Freight.', abstained: false, alternatives: [], gaps: [],
  next_steps: ['Request the invoice for the second transfer'], findings: [
    {statement: 'No invoice matches the second transfer.', kind: 'hypothesis', citations: [line9]},
    {statement: 'Two transfers reached Harbor Freight.', kind: 'source_assertion', citations: [line4, page1, line9]}]};
type Clickable = {readonly onClick?: unknown; readonly children?: unknown};
function buttons(node: unknown): ReactElement<Clickable>[] {
  if (Array.isArray(node)) return node.flatMap(buttons);
  if (!isValidElement<Clickable>(node)) return [];
  return [...(node.type === 'button' ? [node] : []), ...buttons(node.props.children)];
}
function drafted(result: NonNullable<Run['result']>, answer?: AnswerOrigin) {
  const drafts: ProposalDraft[] = []; let tree: unknown;
  function Harness() {
    const element = EvidenceAnswer({mode: 'evidence_search', result, canDraft: true, completed: true, historyOnly: false,
      origin: answer, onReference: () => {}, onPropose: draft => {drafts.push(draft);}});
    tree = element; return element;
  }
  renderToStaticMarkup(withSession(<Harness />));
  for (const button of buttons(tree)) if (typeof button.props.onClick === 'function') button.props.onClick();
  return drafts;
}

test('Draft task from these sources proposes a task whose proof is a finding\'s first evidence by citation number, naming the answer\'s turn', () => {
  expect(drafted(invoices, origin)).toStrictEqual([
    {action: 'create_task', title: '', proof: {evidence_id: 'ev-2', quote: line9.quote}, origin},
    {action: 'create_task', title: '', proof: {evidence_id: 'ev-2', quote: line9.quote}, origin},
    {action: 'create_task', title: 'Request the invoice for the second transfer', origin},
  ]);
});

test('Propose task keeps the step as its title with no proof, and drafts outside a conversation turn carry no origin', () => {
  expect(drafted(invoices)).toStrictEqual([
    {action: 'create_task', title: '', proof: {evidence_id: 'ev-2', quote: line9.quote}},
    {action: 'create_task', title: '', proof: {evidence_id: 'ev-2', quote: line9.quote}},
    {action: 'create_task', title: 'Request the invoice for the second transfer'},
  ]);
});

test('a draft\'s proof is the first cited source by citation number, and its sources stop at the 20 a proposal accepts', () => {
  const many = Array.from({length: 25}, (_, index) => cited(`ev-${index + 1}`, `Ledger line ${index + 1}`, `Transfer ${index + 1}`));
  const result = {...invoices, next_steps: [], findings: [
    {statement: 'The last transfer.', kind: 'source_assertion' as const, citations: [many[24] ?? line4]},
    {statement: 'Every transfer.', kind: 'source_assertion' as const, citations: many}]};
  const [, draft] = drafted(result, origin);
  expect(draft?.proof).toStrictEqual({evidence_id: 'ev-25', quote: 'Transfer 25'});
  const references = evidenceReferences(result);
  const sources = draftSources(references, citationNumbers(result), references.map((_, index) => index));
  expect(sources.evidenceIds).toEqual(['ev-25', ...many.slice(0, 19).map(item => item.evidence_id)]);
  expect(sources.quote).toBe('Transfer 25');
});
