import {chromium, expect as browserExpect, type Browser, type Page, type Request, type Route} from '@playwright/test';
import {build} from 'vite';
import {afterAll, afterEach, beforeAll, expect, it} from 'vitest';
import {analyticalTrace} from './analyticalTestFixtures';

let browser: Browser;
let script = '';
const pages: Page[] = [];
const origin = 'http://127.0.0.1:8077';
const tracePath = '/api/conversations/conversation%2Fid/turns/turn%2Fid/trace';
const nextPath = '/api/conversations/next-conversation/turns/next-turn/trace';

beforeAll(async () => {
  const source = decodeURIComponent(new URL('./useStepTrace.ts', import.meta.url).pathname);
  const session = decodeURIComponent(new URL('../api/session.ts', import.meta.url).pathname);
  const built = await build({configFile: false, envDir: false, logLevel: 'error', esbuild: {jsx: 'automatic'},
    plugins: [{name: 'trace-hook-fixture', resolveId: id => id === 'trace-hook.tsx' ? id : null,
      load: id => id === 'trace-hook.tsx' ? `
        import React, {useEffect, useState} from 'react';
        import {createRoot} from 'react-dom/client';
        import {useStepTrace} from '${source}';
        import {SessionContext} from '${session}';
        const signedIn = {token: 'synthetic-owner', config: {}, session: {}, signOut() {}, refresh() {}};
        function Hook({enabled, scope, active}) {
          const state = useStepTrace(scope, enabled, active);
          useEffect(() => {
            document.getElementById('committed').textContent = JSON.stringify({enabled, hidden: document.hidden, runId: scope.runId});
          });
          return <><output id="state">{JSON.stringify({trace: state.trace, error: state.error})}</output>
            <button onClick={state.refresh}>Refresh</button></>;
        }
        function App() {
          const [mounted, setMounted] = useState(true), [enabled, setEnabled] = useState(true);
          const [scope, setScope] = useState({conversationId: 'conversation/id', turnId: 'turn/id', runId: 'private-1'});
          return <><output id="committed"/><button onClick={() => setEnabled(!enabled)}>Toggle enabled</button>
            <button onClick={() => setMounted(false)}>Unmount</button>
            <button onClick={() => setScope({conversationId: 'next-conversation', turnId: 'next-turn', runId: 'next-run'})}>Change scope</button>
            <SessionContext.Provider value={signedIn}>{mounted && <Hook enabled={enabled} scope={scope} active={true}/>}</SessionContext.Provider></>;
        }
        createRoot(document.getElementById('root')).render(<App/>);
      ` : null}], build: {write: false, minify: false, rollupOptions: {input: 'trace-hook.tsx', output: {inlineDynamicImports: true}}}});
  if (!('output' in built)) throw new TypeError('Expected an in-memory fixture build');
  script = built.output.filter(item => item.type === 'chunk').map(item => item.code).join('');
  browser = await chromium.launch({headless: true});
}, 30000);
afterEach(async () => {await Promise.all(pages.splice(0).map(page => page.close()));});
afterAll(async () => {await browser?.close();});

async function mount(hidden = false) {
  const page = await browser.newPage(); pages.push(page); page.setDefaultTimeout(3000);
  await page.clock.install();
  await page.addInitScript(value => Object.defineProperty(document, 'hidden', {configurable: true, value}), hidden);
  const requests: Request[] = [], routes: Route[] = [];
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url());
    expect(url.origin).toBe(origin); expect(request.method()).toBe('GET');
    if (url.pathname === '/') return route.fulfill({contentType: 'text/html', body: '<div id="root"></div><script type="module" src="/fixture.js"></script>'});
    if (url.pathname === '/fixture.js') return route.fulfill({contentType: 'text/javascript', body: script});
    expect([tracePath, nextPath]).toContain(url.pathname);
    requests.push(request); routes.push(route);
  });
  await page.goto(origin);
  const committed = (value: boolean, enabled = true, runId = 'private-1') =>
    browserExpect(page.locator('#committed')).toHaveText(JSON.stringify({enabled, hidden: value, runId}));
  await committed(hidden);
  return {page, requests, committed,
    async reply(index: number, body: unknown = analyticalTrace, status = 200) {
      await browserExpect.poll(() => routes.length).toBeGreaterThan(index);
      const route = routes[index]; if (!route) throw new TypeError('Expected an intercepted request');
      await route.fulfill({status, contentType: 'application/json', body: JSON.stringify(body)});
    },
    async visibility(value: boolean) {
      await page.evaluate(next => {
        Object.defineProperty(document, 'hidden', {configurable: true, value: next});
        document.dispatchEvent(new Event('visibilitychange'));
      }, value);
      await committed(value);
    },
  };
}

it('does not read a hidden document and resumes the exact scoped GET when visible', async () => {
  // Given an active turn in an initially hidden document.
  const fixture = await mount(true);
  await fixture.page.clock.runFor(10000);
  expect(fixture.requests).toHaveLength(0);
  // When the document becomes visible and its effects commit.
  await fixture.visibility(false);
  await fixture.reply(0);
  // Then the real loader returns this conversation turn's run through the encoded authenticated route.
  await browserExpect(fixture.page.locator('#state')).toHaveText(JSON.stringify({trace: analyticalTrace, error: ''}));
  expect(fixture.requests).toHaveLength(1);
  expect(fixture.requests[0]?.url()).toBe(origin + tracePath);
  expect(fixture.requests[0]?.headers().authorization).toBe('Bearer synthetic-owner');
});

it('pauses scheduled polling while document.hidden and resumes without overlapping reads', async () => {
  // Given a recorded trace with another active-turn poll scheduled.
  const fixture = await mount();
  await fixture.reply(0);
  await browserExpect(fixture.page.locator('#state')).toHaveText(JSON.stringify({trace: analyticalTrace, error: ''}));
  // When visibility becomes hidden and the cleanup effect has committed.
  await fixture.visibility(true);
  await fixture.page.clock.runFor(10000);
  expect(fixture.requests).toHaveLength(1);
  // Then showing the document starts exactly one fresh read, never overlapping it.
  await fixture.visibility(false);
  await browserExpect.poll(() => fixture.requests.length).toBe(2);
  await fixture.page.clock.runFor(10000);
  expect(fixture.requests).toHaveLength(2);
  await fixture.reply(1, {...analyticalTrace, dispatches: 3});
  await browserExpect(fixture.page.locator('#state')).toHaveText(JSON.stringify({trace: {...analyticalTrace, dispatches: 3}, error: ''}));
});

it.each(['hidden', 'disabled', 'scope', 'unmount'] as const)('aborts an in-flight read and discards its late success on %s', async reason => {
  // Given a trace request whose HTTP response has not arrived.
  const fixture = await mount();
  await browserExpect.poll(() => fixture.requests.length).toBe(1);
  const aborted = fixture.page.waitForEvent('requestfailed', request => request.url() === origin + tracePath);
  // When the hook is hidden, disabled, moved to another scope, or unmounted.
  switch (reason) {
    case 'hidden': await fixture.visibility(true); break;
    case 'disabled':
      await fixture.page.getByRole('button', {name: 'Toggle enabled'}).click();
      await fixture.committed(false, false); break;
    case 'scope':
      await fixture.page.getByRole('button', {name: 'Change scope'}).click();
      await fixture.committed(false, true, 'next-run'); break;
    case 'unmount':
      await fixture.page.getByRole('button', {name: 'Unmount', exact: true}).click();
      await browserExpect(fixture.page.locator('#state')).toHaveCount(0); break;
  }
  // Then the browser observes an actual abort and cannot publish the late old response.
  expect((await aborted).failure()?.errorText).toContain('ERR_ABORTED');
  await fixture.reply(0);
  if (reason === 'unmount') await browserExpect(fixture.page.locator('#state')).toHaveCount(0);
  else await browserExpect(fixture.page.locator('#state')).toHaveText(JSON.stringify({trace: null, error: ''}));
  if (reason === 'scope') {
    const next = {...analyticalTrace, run_id: 'next-run'};
    await fixture.reply(1, next);
    await browserExpect(fixture.page.locator('#state')).toHaveText(JSON.stringify({trace: next, error: ''}));
  } else {
    await fixture.page.clock.runFor(10000);
    expect(fixture.requests).toHaveLength(1);
  }
});

it('keeps the last good trace on a failed refresh and clears the error after a successful retry', async () => {
  // Given a previously validated trace.
  const fixture = await mount();
  await fixture.reply(0);
  await browserExpect(fixture.page.locator('#state')).toHaveText(JSON.stringify({trace: analyticalTrace, error: ''}));
  // When an explicit refresh receives a server error.
  await fixture.page.getByRole('button', {name: 'Refresh', exact: true}).click();
  await fixture.reply(1, {detail: 'Synthetic trace temporarily unavailable'}, 503);
  // Then the error is visible without discarding the recorded trace, and retry can recover.
  await browserExpect(fixture.page.locator('#state')).toHaveText(JSON.stringify({trace: analyticalTrace, error: 'Synthetic trace temporarily unavailable'}));
  await fixture.page.getByRole('button', {name: 'Refresh', exact: true}).click();
  const next = {...analyticalTrace, dispatches: 4};
  await fixture.reply(2, next);
  await browserExpect(fixture.page.locator('#state')).toHaveText(JSON.stringify({trace: next, error: ''}));
});

it.each(['run_id'] as const)('rejects a schema-valid response with another %s', async field => {
  // Given a request for the exact current conversation turn and private run.
  const fixture = await mount();
  // When the server returns a schema-valid trace of a different run.
  await fixture.reply(0, {...analyticalTrace, [field]: 'another-synthetic-scope'});
  // Then the hook exposes the real loader rejection and never publishes that trace.
  await browserExpect(fixture.page.locator('#state')).toHaveText(JSON.stringify({trace: null, error: 'Trace response does not match this turn.'}));
});
