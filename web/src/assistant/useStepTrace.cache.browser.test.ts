import {chromium, expect as browserExpect, type Browser, type Page, type Route} from '@playwright/test';
import {build} from 'vite';
import {afterAll, afterEach, beforeAll, expect, it} from 'vitest';
import {analyticalTrace} from './analyticalTestFixtures';
import type {AnalyticalTrace, TraceScope} from './analyticalTrace';

let browser: Browser, script = '';
const pages: Page[] = [];
const origin = 'http://step-trace.test';
beforeAll(async () => {
  const source = decodeURIComponent(new URL('./useStepTrace.ts', import.meta.url).pathname);
  const session = decodeURIComponent(new URL('../api/session.ts', import.meta.url).pathname);
  const built = await build({configFile: false, envDir: false, logLevel: 'error', esbuild: {jsx: 'automatic'},
    plugins: [{name: 'trace-cache-fixture', resolveId: id => id === 'cache.tsx' ? id : null,
      load: id => id === 'cache.tsx' ? `
        import React, {useState} from 'react'; import {createRoot} from 'react-dom/client';
        import {useStepTrace} from '${source}'; import {SessionContext} from '${session}';
        const data = JSON.parse(document.getElementById('fixture').textContent);
        function Hook({index, scope, enabled, active}) {
          const state = useStepTrace({...scope, turnId: scope.turnId + index, runId: scope.runId + index}, enabled, active);
          return <section><output className="state">{JSON.stringify({trace: state.trace, error: state.error})}</output>
            <button onClick={state.refresh}>Refresh {index}</button></section>;
        }
        function App() {
          const [enabled, setEnabled] = useState(true), [active, setActive] = useState(data.active);
          const [token, setToken] = useState('owner');
          const [scope, setScope] = useState({conversationId: 'conversation', turnId: 'turn-', runId: 'run-'});
          return <SessionContext.Provider value={{token, config: {}, session: {}, signOut() {}, refresh() {}}}>
            <button onClick={() => setEnabled(!enabled)}>Toggle enabled</button>
            <button onClick={() => setToken('next-' + token)}>token</button>
            <button onClick={() => setActive(!active)}>Toggle active</button>
            {Object.keys(scope).map(field => <button key={field} onClick={() => setScope({...scope, [field]: 'next-' + scope[field]})}>{field}</button>)}
            <output id="controls">{JSON.stringify({enabled, active})}</output>
            {Array.from({length: data.count}, (_, index) => <Hook key={index} {...{index, scope, enabled, active}}/>)}</SessionContext.Provider>;
        } createRoot(document.getElementById('root')).render(<App/>);` : null}],
    build: {write: false, minify: false, rollupOptions: {input: 'cache.tsx', output: {inlineDynamicImports: true}}}});
  if (!('output' in built)) throw new TypeError('Expected in-memory fixture');
  script = built.output.filter(item => item.type === 'chunk').map(item => item.code).join('');
  browser = await chromium.launch({headless: true});
}, 30000);
afterEach(async () => {await Promise.all(pages.splice(0).map(page => page.close()));});
afterAll(async () => {await browser?.close();}, 60000);

async function mount(count = 1, active = false) {
  const page = await browser.newPage(); pages.push(page); page.setDefaultTimeout(3000);
  await page.clock.install();
  await page.addInitScript(() => Object.defineProperty(document, 'hidden', {configurable: true, value: false}));
  const routes: Route[] = [];
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    expect(url.origin).toBe(origin); expect(route.request().method()).toBe('GET');
    if (url.pathname === '/') return route.fulfill({contentType: 'text/html', body: `<div id="root"></div><script id="fixture" type="application/json">${JSON.stringify({count, active})}</script><script type="module" src="/fixture.js"></script>`});
    if (url.pathname === '/fixture.js') return route.fulfill({contentType: 'text/javascript', body: script});
    expect(url.pathname).toMatch(/^\/api\/conversations\/.+\/turns\/.+\/trace$/);
    routes.push(route);
  });
  await page.goto(origin);
  await browserExpect(page.locator('.state')).toHaveCount(count);
  return {page, routes,
    async reply(index: number, overrides: Partial<AnalyticalTrace> = {}, status = 200) {
      await browserExpect.poll(() => routes.length).toBeGreaterThan(index);
      const route = routes[index]; if (!route) throw new TypeError('Missing route');
      const url = new URL(route.request().url()), parts = url.pathname.split('/');
      const runId = (parts[5] ?? '').replace('turn-', 'run-');
      const trace = {...analyticalTrace, run_id: runId, ...overrides};
      await route.fulfill({status, json: status === 200 ? trace : {detail: 'Trace unavailable'}});
      return trace;
    },
    async visibility(hidden: boolean) {
      await page.evaluate(value => {
        Object.defineProperty(document, 'hidden', {configurable: true, value});
        document.dispatchEvent(new Event('visibilitychange'));
      }, hidden);
      await page.clock.runFor(50);
    },
  };
}

it.each(['foreground', 'panel'] as const)('fetches 27 completed turns once across three %s visibility toggles', async target => {
  const fixture = await mount(27);
  await Promise.all(Array.from({length: 27}, (_, index) => fixture.reply(index)));
  await browserExpect(fixture.page.locator('.state').filter({hasText: '"outcome":"completed"'})).toHaveCount(27);
  expect(fixture.routes).toHaveLength(27);
  for (let toggle = 0; toggle < 3; toggle++) {
    if (target === 'foreground') {
      await fixture.visibility(true); await fixture.visibility(false);
    } else {
      await fixture.page.getByRole('button', {name: 'Toggle enabled'}).click();
      await fixture.page.getByRole('button', {name: 'Toggle enabled'}).click();
    }
  }
  await fixture.page.clock.runFor(10000);
  console.info(`27 completed turns: open=27; after 3 ${target} toggles=`, fixture.routes.length);
  expect(fixture.routes).toHaveLength(27);
});

it.each(['token', 'conversationId', 'turnId', 'runId'] satisfies ('token' | keyof TraceScope)[])(
  'discards a completed trace immediately when %s changes in the same mounted hook', async field => {
    const fixture = await mount();
    const trace = await fixture.reply(0);
    await browserExpect(fixture.page.locator('.state')).toHaveText(JSON.stringify({trace, error: ''}));
    await fixture.page.getByRole('button', {name: field, exact: true}).click();
    await browserExpect.poll(() => fixture.routes.length).toBe(2);
    await browserExpect(fixture.page.locator('.state')).toHaveText(JSON.stringify({trace: null, error: ''}), {timeout: 1000});
    const next = await fixture.reply(1, {run_id: field === 'runId' ? 'next-run-0' : 'run-0', user_id: 'next-scope'});
    await browserExpect(fixture.page.locator('.state')).toHaveText(JSON.stringify({trace: next, error: ''}));
    expect(fixture.routes[1]?.request().headers().authorization).toBe(field === 'token' ? 'Bearer next-owner' : 'Bearer owner');
  });

it('polls active turns, reads final state once, and explicitly refreshes cached terminal state', async () => {
  const fixture = await mount(1, true);
  const first = await fixture.reply(0, {outcome: 'running', dispatches: 1});
  await browserExpect(fixture.page.locator('.state')).toHaveText(JSON.stringify({trace: first, error: ''}));
  await fixture.page.clock.runFor(3000);
  const polled = await fixture.reply(1, {outcome: 'running', dispatches: 2});
  await browserExpect(fixture.page.locator('.state')).toHaveText(JSON.stringify({trace: polled, error: ''}));
  await fixture.visibility(true); await fixture.page.clock.runFor(10000);
  expect(fixture.routes).toHaveLength(2);
  await fixture.visibility(false);
  const resumed = await fixture.reply(2, {outcome: 'running', dispatches: 3});
  await browserExpect(fixture.page.locator('.state')).toHaveText(JSON.stringify({trace: resumed, error: ''}));
  await fixture.page.getByRole('button', {name: 'Toggle active'}).click();
  const final = await fixture.reply(3, {outcome: 'completed', dispatches: 4});
  await browserExpect(fixture.page.locator('.state')).toHaveText(JSON.stringify({trace: final, error: ''}));
  await fixture.visibility(true); await fixture.visibility(false); await fixture.page.clock.runFor(10000);
  expect(fixture.routes).toHaveLength(4);
  await fixture.page.getByRole('button', {name: 'Refresh 0', exact: true}).click();
  const refreshed = await fixture.reply(4, {outcome: 'interrupted', dispatches: 4});
  await browserExpect(fixture.page.locator('.state')).toHaveText(JSON.stringify({trace: refreshed, error: ''}));
  await fixture.page.clock.runFor(10000);
  expect(fixture.routes).toHaveLength(5);
});

it('keeps a completed trace on explicit refresh failure and recovers only through Refresh', async () => {
  const fixture = await mount();
  const trace = await fixture.reply(0);
  await browserExpect(fixture.page.locator('.state')).toHaveText(JSON.stringify({trace, error: ''}));
  await fixture.page.getByRole('button', {name: 'Refresh 0', exact: true}).click();
  await fixture.reply(1, {}, 403);
  await browserExpect(fixture.page.locator('.state')).toHaveText(JSON.stringify({trace, error: 'Trace unavailable'}));
  await fixture.visibility(true); await fixture.visibility(false); await fixture.page.clock.runFor(10000);
  expect(fixture.routes).toHaveLength(2);
  await fixture.page.getByRole('button', {name: 'Refresh 0', exact: true}).click();
  const next = await fixture.reply(2, {dispatches: 4});
  await browserExpect(fixture.page.locator('.state')).toHaveText(JSON.stringify({trace: next, error: ''}));
});
