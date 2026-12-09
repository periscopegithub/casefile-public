import {chromium, expect as browserExpect, type Browser, type Page} from '@playwright/test';
import {afterAll, beforeAll, describe, expect, it} from 'vitest';
import {bundle, sourcePath} from '../test/browserBuild';

let browser: Browser, script = '', css = '';
const origin = 'http://citation-marker.test', STYLES = '/citation-marker-styles';
beforeAll(async () => {
  ({script, css} = await bundle(`
    import {useState} from 'react'; import {createRoot} from 'react-dom/client';
    import {AssistantLayers} from '${sourcePath('assistant/AssistantLayers.tsx')}';
    import {CitationMarker} from '${sourcePath('assistant/CitationMarker.tsx')}';
    import '${sourcePath('styles/app.css')}';
    const reference={kind:'evidence',id:'ledger-line',evidence_id:'E1',locator:'Ledger line 4',quote:'Transfer to Harbor Freight'};
    function App(){const[closed,setClosed]=useState(false),[opened,setOpened]=useState('');
      return <AssistantLayers onClose={()=>setClosed(true)}><output id="closed">{String(closed)}</output><output id="opened">{opened}</output>
        <div style={{width:400,marginLeft:200,paddingTop:240}}>
          <textarea aria-label="Synthetic composer"/><button type="button">Other control</button>
          <p>Two transfers <CitationMarker reference={reference} number={1} onOpen={value=>setOpened(value.id)}/></p>
        </div></AssistantLayers>;}
    createRoot(document.getElementById('root')).render(<App/>);`));
  browser = await chromium.launch({headless: true});
}, 60000);
afterAll(async () => {await browser?.close();}, 60000);

async function mount(page: Page) {
  page.setDefaultTimeout(3000);
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin === origin && url.pathname === '/') return route.fulfill({contentType: 'text/html',
      body: `<html class="dark"><link rel="stylesheet" href="${STYLES}"><div id="root"></div><script type="module" src="/test.js"></script></html>`});
    if (url.origin === origin && url.pathname === '/test.js') return route.fulfill({contentType: 'text/javascript', body: script});
    if (url.origin === origin && url.pathname === STYLES) return route.fulfill({contentType: 'text/css', body: css});
    errors.push(`Unexpected request: ${url.href}`); return route.abort();
  });
  await page.goto(origin);
  return {errors, marker: page.locator('.assistant-citation')};
}

describe('citation marker preview', () => {
  it.each(['Synthetic composer', 'Other control'] as const)('closes a hover preview on Escape and leaves focus on %s', async name => {
    const page = await browser.newPage({viewport: {width: 1280, height: 800}});
    try {
      const {errors, marker} = await mount(page);
      const focused = name === 'Synthetic composer' ? page.getByRole('textbox', {name}) : page.getByRole('button', {name, exact: true});
      await focused.focus();
      await marker.hover();
      await browserExpect(page.getByRole('tooltip')).toBeVisible();
      await page.keyboard.press('Escape');
      await browserExpect(page.getByRole('tooltip')).toHaveCount(0);
      await browserExpect(focused).toBeFocused();
      await browserExpect(marker).not.toBeFocused();
      await browserExpect(page.locator('#closed')).toHaveText('false');
      expect(errors).toEqual([]);
    } finally {await page.close();}
  }, 15000);
  it('closes a keyboard preview on Escape with focus kept on the marker, so the next Escape reaches the panel', async () => {
    const page = await browser.newPage({viewport: {width: 1280, height: 800}});
    try {
      const {errors, marker} = await mount(page);
      await marker.focus();
      await browserExpect(page.getByRole('tooltip')).toBeVisible();
      await page.keyboard.press('Escape');
      await browserExpect(page.getByRole('tooltip')).toHaveCount(0);
      await browserExpect(marker).toBeFocused();
      await browserExpect(page.locator('#closed')).toHaveText('false');
      await page.keyboard.press('Escape');
      await browserExpect(page.locator('#closed')).toHaveText('true');
      expect(errors).toEqual([]);
    } finally {await page.close();}
  }, 15000);
  it('still opens its reference when clicked', async () => {
    const page = await browser.newPage({viewport: {width: 1280, height: 800}});
    try {
      const {errors, marker} = await mount(page);
      await browserExpect(marker).toHaveText('[1]');
      await browserExpect(marker).toHaveAccessibleName('Reference 1 · Evidence · Ledger line 4');
      await marker.click();
      await browserExpect(page.locator('#opened')).toHaveText('ledger-line');
      await browserExpect(page.getByRole('tooltip')).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally {await page.close();}
  }, 15000);
});
