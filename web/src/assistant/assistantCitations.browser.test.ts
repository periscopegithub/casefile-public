import {chromium, expect as browserExpect, type Browser, type Page} from '@playwright/test';
import {afterAll, beforeAll, describe, expect, it} from 'vitest';
import {bundle, sourcePath} from '../test/browserBuild';
import {themeColor} from './answerReviewBrowser.testSupport';

let browser: Browser, script = '', css = '';
const STYLES = '/citations-styles';
beforeAll(async () => {
  ({script, css} = await bundle(`
    import {useState} from 'react'; import {createRoot} from 'react-dom/client';
    import {SessionContext} from '${sourcePath('api/session.ts')}';
    import {AnalyticalAnswer} from '${sourcePath('assistant/AnalyticalAnswer.tsx')}';
    import {ChatRun} from '${sourcePath('assistant/ChatRun.tsx')}';
    import {AssistantLayers} from '${sourcePath('assistant/AssistantLayers.tsx')}';
    import {analyticalResult, answerSession, chatRunProps, chatTurn} from '${sourcePath('assistant/analyticalTestFixtures.ts')}';
    import '${sourcePath('styles/app.css')}';
    const failed = chatTurn({id: 'r1', question: 'How much was paid?', status: 'failed', mode: 'evidence_search', created_at: '2026-10-12',
      result: null, steps: [], error: 'Analytical time limit reached', model: '', attempts: 1});
    function App(){const[opened,setOpened]=useState(''),[closed,setClosed]=useState(false);
      if(location.search==='?error')return <div style={{width:400}}><ChatRun {...chatRunProps(failed)}/></div>;
      const result={...analyticalResult,interpretation:'# Header\\n\\n> Model claim\\n\\n[Safe](https://example.test/source)\\n\\n<img src="https://bad.test/pixel" onerror="alert(1)">\\n\\nKnown [[evidence-hash]], **[[summary-hash]]**.'};
      return <AssistantLayers onClose={()=>setClosed(true)}><output id="opened">{opened}</output>
        <output id="closed">{String(closed)}</output><textarea aria-label="Synthetic composer"/><div style={{width:400,marginLeft:600}}>
        <AnalyticalAnswer result={result} canDraft={false} onReference={reference=>setOpened(reference.id)} onPropose={()=>{}}/></div></AssistantLayers>;}
    createRoot(document.getElementById('root')).render(<SessionContext.Provider value={answerSession}><App/></SessionContext.Provider>);`));
  browser = await chromium.launch({headless: true});
}, 60000);
afterAll(async () => {await browser?.close();}, 60000);
async function mount(page: Page, query = '') {
  page.setDefaultTimeout(2000);
  const errors: string[] = [], outbound: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('console', message => {if (message.type() === 'error') errors.push(message.text());});
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin !== 'http://127.0.0.1:8077') {outbound.push(url.href); return route.abort();}
    if (url.pathname === '/') return route.fulfill({contentType: 'text/html', headers: {'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src data:; img-src 'none'"}, body: `<html class="dark"><link rel="stylesheet" href="${STYLES}"><div id="root"></div><script type="module" src="/test.js"></script></html>`});
    if (url.pathname === '/test.js') return route.fulfill({contentType: 'text/javascript', body: script});
    if (url.pathname === STYLES) return route.fulfill({contentType: 'text/css', body: css});
    // The answer reads its cited source for a label; an empty label names no source.
    if (url.pathname === '/api/sources/E1') return route.fulfill({json: {id: 'E1', title: 'Document', kind: 'text', content: 'Document text',
      occurred_at: '2026-10-12', locator: 'Full record', version: 1, source_label: ''}});
    errors.push(`Unexpected request: ${url.pathname}`); return route.abort();
  });
  await page.goto(`http://127.0.0.1:8077/${query}`);
  return {errors, outbound};
}
describe('P3 source previews', () => {
  it('keeps failure reasons readable against the dark theme background', async () => {
    // Given a failed turn whose error the run recorded.
    const page = await browser.newPage({colorScheme: 'dark'});
    try {
      await mount(page, '?error');
      const error = page.getByText('Analytical time limit reached', {exact: true});
      await browserExpect(error).toBeVisible();
      // Then the error text has at least 4.5:1 contrast against the nearest painted background.
      const contrast = await error.evaluate(element => {
        const luminance = (color: string) => {
          const channels = color.match(/\d+/g)?.slice(0, 3).map(Number);
          if (!channels || channels.length !== 3) throw new Error('Expected computed RGB');
          return channels.reduce((sum, channel, index) => {
            const value = channel / 255;
            return sum + (value <= .04045 ? value / 12.92 : ((value + .055) / 1.055) ** 2.4) * (index === 0 ? .2126 : index === 1 ? .7152 : .0722);
          }, 0);
        };
        let painted: Element | null = element;
        while (painted && /rgba\(.*, 0\)$|transparent/.test(getComputedStyle(painted).backgroundColor)) painted = painted.parentElement;
        const foreground = luminance(getComputedStyle(element).color), background = luminance(getComputedStyle(painted ?? document.body).backgroundColor);
        return (Math.max(foreground, background) + .05) / (Math.min(foreground, background) + .05);
      });
      expect(contrast, 'dark failure contrast').toBeGreaterThanOrEqual(4.5);
    } finally {await page.close();}
  }, 15000);
  it('dismisses a mouse-hover preview on Escape when focus starts in the composer', async () => {
    const page = await browser.newPage({viewport:{width:1280,height:800}});
    try {
      await mount(page);
      const composer = page.getByRole('textbox',{name:'Synthetic composer'});
      await composer.focus();
      const marker = page.getByRole('button',{name:'Reference 1 · Evidence · Document page 2',exact:true}).first();
      await marker.hover(); await browserExpect(page.getByRole('tooltip')).toBeVisible();
      await page.keyboard.press('Escape');
      await browserExpect(page.getByRole('tooltip')).toHaveCount(0, {timeout:1500});
      await browserExpect(composer).toBeFocused(); await browserExpect(page.locator('#closed')).toHaveText('false');
    } finally {await page.close();}
  }, 15000);
  it('keeps Sources collapsed, previews exact source content, and dismisses only the preview', async () => {
    const page = await browser.newPage({viewport: {width: 1280, height: 800}});
    try {
      const {errors, outbound} = await mount(page);
      const marker = page.getByRole('button', {name: 'Reference 1 · Evidence · Document page 2', exact: true}).first();
      await browserExpect(page.getByText('Exact quote: "an assertion", not a finding.', {exact: true})).not.toBeVisible();
      await marker.focus();
      const preview = page.getByRole('tooltip');
      await browserExpect(preview).toContainText('From the record');
      await browserExpect(preview).toContainText('Document page 2');
      await browserExpect(preview).toContainText('Exact quote: "an assertion", not a finding.');
      expect(await preview.locator('.assistant-preview-value').evaluate(element => getComputedStyle(element).webkitLineClamp)).toBe('3');
      await marker.press('Escape'); await browserExpect(preview).toHaveCount(0);
      await browserExpect(page.locator('#closed')).toHaveText('false');
      await marker.click(); await browserExpect(page.locator('#opened')).toHaveText('evidence-hash');
      await page.getByText('Sources (3)', {exact: true}).click();
      await browserExpect(page.getByRole('region', {name: 'Read-only server references'}).getByText('Exact quote: "an assertion", not a finding.', {exact: true})).toBeVisible();
      const link = page.getByRole('link', {name: /^Safe/});
      await browserExpect(link.locator('[aria-label="External link"]')).toHaveText('↗');
      await browserExpect(link).toHaveAttribute('rel', 'noopener noreferrer');
      await browserExpect(link).toHaveAttribute('target', '_blank');
      expect(errors).toEqual([]); expect(outbound).toEqual([]);
    } finally {await page.close();}
  }, 15000);
  it('shows exact calculated values and a distinct quote style', async () => {
    // Given the analytical answer in the dark theme.
    const page = await browser.newPage({viewport: {width: 1280, height: 800}, colorScheme: 'dark'});
    try {
      const {errors} = await mount(page);
      await browserExpect(page.locator('.assistant-markdown blockquote')).toBeVisible();
      // When the calculated summary's marker is focused.
      const marker = page.getByRole('button', {name: 'Reference 2 · Calculated summary · Balance', exact: true});
      await marker.focus();
      // Then the preview shows the exact value on the popover surface, in a record style unlike the model's quote.
      const preview = page.getByRole('tooltip');
      await browserExpect(preview).toContainText('9007199254740993.0100 minor units · USD');
      expect(await preview.evaluate(element => getComputedStyle(element).backgroundColor)).toBe(await themeColor(page, '--popover'));
      const model = await page.locator('.assistant-markdown blockquote').evaluate(element => ({border: getComputedStyle(element).borderLeftStyle, font: getComputedStyle(element).fontFamily}));
      const record = await preview.locator('.assistant-record').evaluate(element => ({border: getComputedStyle(element).borderLeftStyle, font: getComputedStyle(element).fontFamily}));
      expect(record.border).not.toBe(model.border); expect(record.font).not.toBe(model.font);
      expect(errors).toEqual([]);
    } finally {await page.close();}
  }, 15000);
});
