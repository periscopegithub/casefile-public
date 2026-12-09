import {expect as browserExpect} from '@playwright/test';
import type {Page} from '@playwright/test';
import {afterAll, beforeAll, expect, test} from 'vitest';
import {bundle, openPage, sourcePath, type Bundle} from '../test/browserBuild';
import {answerReviewBrowser, captureAnswerReview, literalExcerpt, sourceBody, sourceQuote, themeColor} from './answerReviewBrowser.testSupport';

let fixture: Awaited<ReturnType<typeof answerReviewBrowser>>;
let recordFont: Bundle;
// The card route serves the generated card module that the fixture bundled, as the API serves card.js.
const card = 'const {plugin, supportedToolVersions, Card} = window.searchCard; export {plugin, supportedToolVersions, Card};';
const recordFontEntry = `
  import * as React from 'react'; import {createRoot} from 'react-dom/client';
  import {SessionContext} from '${sourcePath('api/session.ts')}';
  import {answerRenderer} from '${sourcePath('assistant/registry.tsx')}';
  import {RuntimeToolCard} from '${sourcePath('assistant/RuntimeToolCard.tsx')}';
  import {recordedStep} from '${sourcePath('assistant/toolCards.ts')}';
  import {answerSession} from '${sourcePath('assistant/analyticalTestFixtures.ts')}';
  import * as searchCard from '${sourcePath('../../src/harbor/assistant/tool_plugins/search_evidence/card.js')}';
  import '${sourcePath('styles/app.css')}';
  window.searchCard = searchCard;
  const quote = 'Paid 1,234.50 to Aster Holdings on 2026-03-04';
  const result = {summary: quote, abstained: false, findings: [{statement: quote, kind: 'source_assertion',
    citations: [{evidence_id: 'E1', locator: 'ledger line 4', quote}]}], alternatives: [], gaps: [], next_steps: []};
  const run = {id: 'r1', question: 'Who was paid?', status: 'completed', mode: 'evidence_search', created_at: '2026-10-12',
    error: null, model: '', attempts: 0, steps: [], result};
  const reference = {kind: 'evidence', id: 'E1-ref', evidence_id: 'E1', locator: 'ledger line 4', quote};
  const step = {sequence: 1, output_sha256: '', reference_ids: ['E1-ref'], tool_version: 'analytical-tools-v8', outcome: 'completed',
    plugin: 'harbor/tool-search-evidence', refusal: null, call: {tool: 'search_evidence', query: 'Aster payment', object_id: '',
      summary_id: '', run_id: '', other_run_id: '', group_index: 0, measure: '', offset: 0, object_set: '', other_object_id: '',
      max_hops: 0, follow_direction: false, object_ids: []}};
  const Answer = answerRenderer('evidence_search');
  createRoot(document.getElementById('root')).render(<SessionContext.Provider value={answerSession}>
    <main style={{width: 400, padding: 16}}>
      <Answer run={run} canDraft={false} historyOnly onReference={() => {}} onPropose={() => {}}/>
      <RuntimeToolCard step={step} {...recordedStep(step, [reference])} onOpen={() => {}} onRunStep={() => {}}/>
    </main></SessionContext.Provider>);`;
beforeAll(async () => {
  [fixture, recordFont] = await Promise.all([answerReviewBrowser(), bundle(recordFontEntry)]);
}, 120000);
afterAll(async () => {await fixture?.browser.close();}, 60000);

async function sourcePane(page: Page) {
  const pane = page.getByRole('complementary', {name: 'Source pane', exact: true});
  await browserExpect(pane).toBeVisible({timeout: 1000});
  return pane;
}

test('renders verbatim evidence text and line breaks with record styling in dark', async () => {
  // Given an evidence search answer whose every text field is a literal excerpt.
  const page = await fixture.browser.newPage({viewport: {width: 1280, height: 800}, colorScheme: 'dark'});
  try {
    const state = await fixture.mount(page);
    // Then each record keeps the excerpt verbatim in the record style, and nothing is parsed as Markdown.
    const records = page.locator('.assistant-record.property-value');
    await browserExpect(records).toHaveCount(5);
    expect(await records.allTextContents()).toEqual(Array.from({length: 5}, () => literalExcerpt));
    expect(await records.first().evaluate(element => {
      const style = getComputedStyle(element);
      return {whiteSpace: style.whiteSpace, font: style.fontFamily, border: style.borderLeftWidth,
        numbers: style.fontVariantNumeric, overflow: element.scrollWidth > element.clientWidth};
    })).toEqual({whiteSpace: 'pre-wrap', font: 'Georgia, "Times New Roman", serif', border: '3px', numbers: 'tabular-nums', overflow: false});
    await browserExpect(page.locator('.assistant a, .assistant em')).toHaveCount(0);
    expect(state.markdownRequests).toHaveLength(0);
    // When the citation marker is clicked, then its evidence opens.
    await page.getByRole('button', {name: 'Reference 1 · Evidence · lines 1–3', exact: true}).click();
    await browserExpect(page.getByLabel('Opened source')).toHaveText('E1');
    await captureAnswerReview(page, 1, 'verbatim-dark');
    expect(state.errors).toEqual([]); expect(state.outbound).toEqual([]);
  } finally {await page.close();}
}, 15000);

test('legacy Live AI loads Markdown while retaining its evidence citations', async () => {
  // Given a Live AI answer whose summary is Markdown.
  const page = await fixture.browser.newPage();
  try {
    const state = await fixture.mount(page, {query: '?live'});
    // Then the Markdown renders, its link is safe, and the evidence citation stays a marker.
    await browserExpect(page.getByRole('heading', {name: 'Heading', exact: true})).toBeVisible();
    await browserExpect(page.getByRole('link', {name: /Read more/})).toHaveAttribute('rel', 'noopener noreferrer');
    await browserExpect(page.getByRole('button', {name: 'Reference 1 · Evidence · lines 1–3', exact: true})).toBeVisible();
    await browserExpect(page.locator('.assistant-record.property-value')).toHaveCount(0);
    expect(state.markdownRequests).toHaveLength(1);
    expect(state.errors).toEqual([]); expect(state.outbound).toEqual([]);
  } finally {await page.close();}
}, 15000);

test.each(['unique', 'duplicate'] as const)('source quote %s in dark retains the exact record with honest highlighting', async source => {
  // Given a cited source read through /api/sources/{id} whose text holds the quote once or twice.
  const page = await fixture.browser.newPage({viewport: {width: 1280, height: 800}, colorScheme: 'dark'});
  try {
    const state = await fixture.mount(page, {query: `?source=${source}`});
    const pane = await sourcePane(page);
    await browserExpect(pane.getByRole('heading', {name: 'Synthetic evidence'})).toBeVisible();
    // Then its controls use the pane's ink, and a highlight uses the theme's primary colour.
    const colors = await pane.evaluate(root => {
      const button = root.querySelector('button'), mark = root.querySelector('mark');
      if (!button) throw new Error('Missing source controls');
      return {ink: getComputedStyle(root).color, buttonInk: getComputedStyle(button).color,
        highlight: mark ? getComputedStyle(mark).backgroundColor : null};
    });
    expect(colors.buttonInk).toBe(colors.ink);
    if (source === 'unique') expect(colors.highlight).toBe(await themeColor(page, '--primary'));
    // And the text is the exact record, highlighted only where the quote is found once.
    expect(await pane.locator('pre').last().textContent()).toBe(sourceBody(source));
    await browserExpect(pane.locator('mark')).toHaveCount(source === 'unique' ? 1 : 0);
    if (source === 'unique') await browserExpect(pane.locator('mark')).toHaveText(sourceQuote);
    else await browserExpect(pane.getByRole('status')).toHaveText("This passage appears 2 times in the source, so it isn't highlighted.");
    await captureAnswerReview(page, 13, `${source}-dark`);
    expect(state.sourceReads).toEqual(['/api/sources/E1']);
    expect(state.errors).toEqual([]); expect(state.outbound).toEqual([]);
  } finally {await page.close();}
}, 15000);

test('search records keep the record font', async () => {
  // Given an evidence search answer and the search_evidence tool card hosted as the co-pilot hosts it.
  const {browser, page, errors} = await openPage(recordFont, path => {
    if (path === '/api/sources/E1') return {json: {id: 'E1', title: 'Ledger', kind: 'text', content: 'ledger', occurred_at: '2026-10-12',
      locator: 'Full record', version: 1, source_label: ''}};
    if (path === '/api/assistant/cards/tool-search-evidence') return {body: card, contentType: 'text/javascript'};
    return undefined;
  });
  try {
    await browserExpect(page.getByRole('heading', {name: 'Evidence search request', exact: true})).toBeVisible();
    await browserExpect(page.getByText('Loading tool card…')).toHaveCount(0);
    // When the answer's Sources are opened.
    await page.getByText('Sources (1)', {exact: true}).click();
    // Then every record, in the answer and in the card, uses the record font with tabular figures.
    const records = page.locator('.assistant-record, .assistant-record .property-value');
    const fonts = () => records.evaluateAll(elements => elements.map(element => {
      const style = getComputedStyle(element);
      return `${element.tagName.toLowerCase()}.${element.className.split(' ').filter((name: string) => /^(assistant-record|property-value)$/.test(name)).join('.')} ${style.fontFamily.split(',')[0]} ${style.fontVariantNumeric}`;
    }));
    const expected = ['p.assistant-record.property-value Georgia tabular-nums', 'p.assistant-record.property-value Georgia tabular-nums',
      'div.assistant-record Georgia tabular-nums', 'pre.property-value Georgia tabular-nums',
      'li.assistant-record Georgia tabular-nums', 'pre.property-value Georgia tabular-nums'];
    expect(await fonts()).toEqual(expected);
    const directory: unknown = import.meta.env.ASSISTANT_REVIEW_CAPTURE_DIR;
    if (typeof directory === 'string' && directory) await page.screenshot({path: `${directory}/record-font-search-card.png`, fullPage: true});
    expect(errors).toEqual([]);
  } finally {await browser.close();}
}, 30000);
