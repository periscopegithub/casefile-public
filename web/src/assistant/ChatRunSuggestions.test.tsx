import {chromium, expect as browserExpect, type Browser, type Page} from '@playwright/test';
import {renderToStaticMarkup} from 'react-dom/server';
import {build} from 'vite';
import {afterAll, afterEach, beforeAll, describe, expect, it} from 'vitest';
import {analyticalResultSchema} from './analyticalContracts';
import {analyticalTrace, answerSession, chatRunProps, withSession} from './analyticalTestFixtures';
import {analyticalTraceSchema, type AnalyticalTrace} from './analyticalTrace';
import {ChatRun} from './ChatRun';
import {chatTurnSchema, type ChatTurn} from './chatContracts';

const result = analyticalResultSchema.parse({label: 'AI interpretation · not a reviewed finding', abstained: false, limitations: [],
  interpretation: 'The vessel and the agent share an owner [[evidence-hash]].',
  claims: [{interpretation: 'They share an owner.', reference_ids: ['evidence-hash']}],
  references: [{kind: 'evidence', id: 'evidence-hash', evidence_id: 'E1', locator: 'Register page 2', quote: 'Owner: Harbor Holdings'}]});
const turn = (status: 'completed' | 'running' = 'completed'): ChatTurn => chatTurnSchema.parse({id: 't1', sequence: 1, selected_objects: [],
  related_objects: [{id: 'O1', name: 'Harbor Holdings'}],
  run: {id: 'private-1', question: 'How are the vessel and the agent connected?', mode: 'personal', status, created_at: '2026-10-30T09:00:00Z',
    result: null, steps: [], error: null, model: 'fixture-model', attempts: 1, analytical_result: status === 'completed' ? result : null}});
const blank = {query: '', object_id: '', summary_id: '', run_id: '', other_run_id: '', group_index: 0, measure: '', offset: 0};
const graphSteps = [
  {tool: 'search_evidence', query: 'owner'},
  {tool: 'analyze_path', object_id: 'V1', other_object_id: 'A1', max_hops: 3},
  {tool: 'compare_objects', object_id: 'V1', other_object_id: 'A1'},
  {tool: 'suggest_graph_view', object_ids: ['V1', 'A1', 'O1']},
  {tool: 'analyze_path', object_id: 'V1', other_object_id: 'A1', max_hops: 3},
].map((call, index) => ({sequence: index + 1, output_sha256: 'c'.repeat(64), reference_ids: ['evidence-hash'], tool_version: 'v1',
  outcome: 'completed', plugin: null, refusal: null, call: {...blank, ...call}}));
const graphTrace = (outcome: AnalyticalTrace['outcome'] = 'completed') => analyticalTraceSchema.parse({...analyticalTrace, outcome, tools: graphSteps});
const origin = {kind: 'assistant', conversation_id: 'c1', turn_id: 't1', sequence: 1};
const steps = {
  path: {step: {label: 'Find path on graph', action: 'graph_find_path', params: {from_id: 'V1', to_id: 'A1'}}, origin},
  compare: {step: {label: 'Compare these two on graph', action: 'open_compare', params: {object_ids: ['V1', 'A1']}}, origin},
  objects: {step: {label: 'Show 3 objects on graph', action: 'open_graph', params: {object_ids: ['V1', 'A1', 'O1']}}, origin},
};

describe('a turn rendered before its trace has loaded', () => {
  it('shows no suggested graph views, only its related objects', () => {
    // Given a completed turn whose trace has not been read, when rendered, then no graph view is suggested yet.
    const html = renderToStaticMarkup(withSession(<ChatRun {...chatRunProps(turn())} />));
    expect(html).not.toContain('Suggested graph views');
    expect(html).toContain('<h4>Explore related objects</h4>');
  });
});

let browser: Browser, script = '';
const pages: Page[] = [];
beforeAll(async () => {
  const source = decodeURIComponent(new URL('./ChatRun.tsx', import.meta.url).pathname);
  const session = decodeURIComponent(new URL('../api/session.ts', import.meta.url).pathname);
  const built = await build({configFile: false, envDir: false, logLevel: 'error', esbuild: {jsx: 'automatic'},
    plugins: [{name: 'chat-run-suggestions', resolveId: id => id === 'chat-run-suggestions.tsx' ? id : null,
      load: id => id === 'chat-run-suggestions.tsx' ? `
        import React, {useState} from 'react'; import {createRoot} from 'react-dom/client'; import {ChatRun} from '${source}';
        import {SessionContext} from '${session}';
        const data = JSON.parse(document.getElementById('fixture').textContent);
        function App() {
          const [turn, setTurn] = useState(data.turn), [shown, setShown] = useState([]);
          return <SessionContext.Provider value={{...data.session, signOut: () => {}, refresh: () => {}}}>
            <button onClick={() => setTurn({...turn, run: {...turn.run, status: 'completed', analytical_result: data.result}})}>Finish</button>
            <output id="steps">{JSON.stringify(shown)}</output>
            <ChatRun {...data.props} run={turn.run} turn={turn} rerun={{blocked: false, onEdit: () => {}, onRerun: async () => {}}}
              nextSteps={{...data.props.nextSteps, onSwitchToEvidence() {}, onOpenStatus() {}, onChangeContext() {}, onRemoveObjects() {}, onTryAskAI() {}}}
              onPropose={() => {}} onReference={() => {}} onObject={() => {}} onInspect={() => {}} onInspectEvidence={() => {}}
              onCancel={async () => {}} onSource={() => {}}
              onRunStep={(step, origin) => setShown(current => [...current, origin ? {step, origin} : {step}])}/>
          </SessionContext.Provider>;
        }
        createRoot(document.getElementById('root')).render(<App/>);` : null}],
    build: {write: false, minify: false, rollupOptions: {input: 'chat-run-suggestions.tsx', output: {inlineDynamicImports: true}}}});
  if (!('output' in built)) throw new TypeError('Expected an in-memory fixture build');
  script = built.output.filter(item => item.type === 'chunk').map(item => item.code).join('');
  browser = await chromium.launch({headless: true});
}, 30000);
afterEach(async () => {await Promise.all(pages.splice(0).map(page => page.close()));});
afterAll(async () => {await browser?.close();});

async function mount(trace: AnalyticalTrace, status: 'completed' | 'running' = 'completed', hold?: Promise<void>) {
  const page = await browser.newPage(); pages.push(page); page.setDefaultTimeout(3000);
  await page.clock.install({time: new Date('2026-10-30T09:01:00Z')});
  const reads: string[] = [], errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  const {run: _run, turn: _turn, ...props} = chatRunProps(turn(status));
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin !== 'http://127.0.0.1:8077' || request.method() !== 'GET') {errors.push(`Forbidden ${request.method()} ${url.href}`); return route.abort();}
    if (url.pathname === '/') return route.fulfill({contentType: 'text/html', body: '<div id="root"></div><script id="fixture" type="application/json">'
      + JSON.stringify({turn: turn(status), result, props, session: answerSession}).replaceAll('<', '\\u003c')
      + '</script><script type="module" src="/fixture.js"></script>'});
    if (url.pathname === '/fixture.js') return route.fulfill({contentType: 'text/javascript', body: script});
    if (url.pathname === '/api/conversations/c1/turns/t1/trace') {reads.push(url.pathname); await hold; return route.fulfill({json: trace});}
    if (url.pathname === '/api/sources/E1') return route.fulfill({status: 404, json: {detail: 'Evidence not found'}});
    errors.push(`Unexpected request ${url.pathname}`); return route.abort();
  });
  await page.goto('http://127.0.0.1:8077/');
  const article = page.getByRole('article', {name: 'Turn 1'});
  return {page, reads, errors, article, suggestions: article.getByRole('region', {name: 'Suggested graph views'}),
    shown: async () => JSON.parse(await page.locator('#steps').innerText()) as unknown};
}

describe('suggested graph views in a completed turn', () => {
  it('appear after "Explore related objects", one button per distinct view, and apply nothing on their own', async () => {
    // Given a completed turn whose trace recorded a path, a comparison and a suggested view (the path twice).
    const {page, errors, article, suggestions, shown} = await mount(graphTrace());
    // When its trace loads.
    await browserExpect(suggestions.getByRole('button')).toHaveText(['Find path on graph', 'Compare these two on graph', 'Show 3 objects on graph']);
    // Then the section follows the related objects, and nothing was applied or focused.
    await browserExpect(article.locator('.chat-response > section > h4')).toHaveText(['Explore related objects', 'Suggested graph views']);
    expect(await shown()).toEqual([]);
    expect(await page.evaluate(() => document.activeElement === document.body)).toBe(true);
    expect(errors).toEqual([]);
  }, 20000);

  it('pass each clicked view up as its co-pilot step exactly once, naming the answer it came from', async () => {
    const {errors, suggestions, shown} = await mount(graphTrace());
    await suggestions.getByRole('button', {name: 'Find path on graph'}).click();
    expect(await shown()).toEqual([steps.path]);
    await suggestions.getByRole('button', {name: 'Compare these two on graph'}).click();
    await suggestions.getByRole('button', {name: 'Show 3 objects on graph'}).click();
    expect(await shown()).toEqual([steps.path, steps.compare, steps.objects]);
    expect(errors).toEqual([]);
  }, 20000);

  it('pass a related object up as an open-graph step only when it is clicked', async () => {
    // Given a completed turn with a related object, when its "Show in graph" button is clicked, then one open_graph step goes up.
    const {errors, article, shown} = await mount(graphTrace());
    await browserExpect(article.getByRole('button', {name: 'Show in graph: Harbor Holdings'})).toBeVisible();
    expect(await shown()).toEqual([]);
    await article.getByRole('button', {name: 'Show in graph: Harbor Holdings'}).click();
    expect(await shown()).toEqual([{step: {label: 'Show in graph: Harbor Holdings', action: 'open_graph', params: {object_ids: ['O1']}}}]);
    expect(errors).toEqual([]);
  }, 20000);

  it('stay the same when the same trace is read again', async () => {
    const {article, reads, errors, suggestions, shown} = await mount(graphTrace());
    await browserExpect(suggestions.getByRole('button')).toHaveCount(3);
    await article.locator('.chat-response > details > summary').click();
    await article.getByRole('button', {name: 'Refresh recorded steps'}).click();
    await browserExpect.poll(() => reads.length).toBe(2);
    await browserExpect(suggestions.getByRole('button')).toHaveText(['Find path on graph', 'Compare these two on graph', 'Show 3 objects on graph']);
    expect(await shown()).toEqual([]);
    expect(errors).toEqual([]);
  }, 20000);

  it('wait for the answer: three polls of a running turn add no section and apply nothing', async () => {
    // Given a running turn whose recorded graph steps have already completed.
    const {page, article, reads, errors, suggestions, shown} = await mount(graphTrace('running'), 'running');
    await browserExpect.poll(() => reads.length).toBe(1);
    // When the trace is polled three more times.
    for (const count of [2, 3, 4]) {
      await page.clock.runFor(3000);
      await browserExpect.poll(() => reads.length).toBe(count);
    }
    // Then no suggestion has appeared or been applied.
    await browserExpect(suggestions).toHaveCount(0);
    expect(await shown()).toEqual([]);
    // When the turn completes, its suggestions appear, still unapplied.
    await page.getByRole('button', {name: 'Finish'}).click();
    await browserExpect(suggestions.getByRole('button')).toHaveCount(3);
    expect(await shown()).toEqual([]);
    await browserExpect(article.locator('.chat-response > section > h4')).toHaveText(['Explore related objects', 'Suggested graph views']);
    expect(errors).toEqual([]);
  }, 20000);
});

describe('a turn whose trace used no graph tools', () => {
  it('renders exactly as it did before its trace loaded, apart from the step summary', async () => {
    // Given a completed turn whose trace read is held back.
    let release = () => {};
    const held = new Promise<void>(resolve => {release = resolve;});
    const {article, reads, errors} = await mount(analyticalTrace, 'completed', held);
    await browserExpect(article).toContainText('The vessel and the agent share an owner');
    await browserExpect.poll(() => reads.length).toBe(1);
    const before = await article.evaluate(element => element.outerHTML);
    // When the trace, which used no graph tools, arrives.
    release();
    await browserExpect(article.locator('.chat-response > details > summary')).toHaveText('Searched evidence 1×');
    // Then the turn is byte for byte unchanged apart from the summary, and it suggests no graph view.
    const after = await article.evaluate(element => element.outerHTML);
    expect(after.replace('Searched evidence 1×', 'Recorded steps · private to you')).toBe(before);
    expect(after).not.toContain('Suggested graph views');
    expect(reads).toHaveLength(1);
    expect(errors).toEqual([]);
  }, 20000);
});
