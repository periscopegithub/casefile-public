import {afterAll, beforeAll, expect, test} from 'vitest';
import {chromium, expect as browserExpect} from '@playwright/test';
import {readFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import tailwindcss from '@tailwindcss/vite';
import {build} from 'vite';

const names = ['search_evidence', 'inspect_object', 'list_summaries', 'inspect_summary', 'contributions', 'compare_summaries', 'case_timeline'];
const root = new URL('../../src/harbor/assistant/tool_plugins/', import.meta.url);
const reference = {kind: 'evidence', id: 'stored-reference', evidence_id: 'stored-evidence', locator: 'Stored page 12', quote: '<script>Stored quote, not executable</script>'};
const value = {kind: 'summary', id: 'stored-value', summary_id: 'summary', run_id: 'r'.repeat(80), input_revision_id: 'revision', result_sha256: 'hash',
  group_index: 0, group_key: 'Stored group', measure: 'amount_minor', value: '900719925474099312345', unit: 'minor_units', currency: 'USD',
  contributing_count: 0, missing_count: 2, null_count: 0};
let browser, script = '', styles = '';
beforeAll(async () => {
  const source = fileURLToPath(new URL('../src/', import.meta.url));
  const result = await build({configFile: false, envDir: false, logLevel: 'error', root: fileURLToPath(new URL('../', import.meta.url)),
    plugins: [tailwindcss(), {name: 'p4-card-harness', resolveId: id => id === 'p4-card-harness' ? id : null,
      load: id => id === 'p4-card-harness' ? `import React,{useState}from'react';import{createRoot}from'react-dom/client';
        import '${source}styles/app.css';import '${source}assistant/cards.css';
        const name=new URLSearchParams(location.search).get('card');
        const url='/api/assistant/cards/tool-'+name.replaceAll('_','-');const module=await import(/* @vite-ignore */url);
        function App(){const[opened,setOpened]=useState(''),[graph,setGraph]=useState(''),[outcome,setOutcome]=useState('completed'),[position,setPosition]=useState(0);return React.createElement('section',{className:'m-4 block w-[400px] max-w-[calc(100vw-32px)] bg-card p-4 text-card-foreground'},
          React.createElement('button',{onClick:()=>setOutcome('started')},'Start step'),
          React.createElement('button',{onClick:()=>setOutcome('failed')},'Fail step'),
          React.createElement('button',{onClick:()=>setOutcome('completed')},'Complete step'),
          React.createElement('button',{onClick:()=>setPosition(4)},'Use explicit positions'),
          React.createElement('div',null,React.createElement(module.Card,{runtime:React,
            input:{tool:name,query:'Stored query',object_id:'stored-object',summary_id:'',run_id:'',other_run_id:'',group_index:position,measure:'',offset:position},
            references:[{number:7,reference:${JSON.stringify(reference)}},{number:12,reference:${JSON.stringify(value)}}],
            unresolvedCount:2,outcome,refusal:outcome==='failed'?'Recorded failure reason':null,onOpen:ref=>setOpened(ref.id),onGraph:setGraph})),
          React.createElement('output',{'aria-label':'Opened reference'},opened),React.createElement('output',{'aria-label':'Graph object'},graph));}
        createRoot(document.getElementById('root')).render(React.createElement(App));` : null}],
    build: {write: false, target: 'es2022', minify: false, assetsInlineLimit: () => true,
      rollupOptions: {input: 'p4-card-harness', output: {inlineDynamicImports: true}}}});
  if (!('output' in result)) throw new Error('Missing browser fixture bundle');
  for (const item of result.output) {
    if (item.type === 'chunk') script += item.code;
    else if (item.fileName.endsWith('.css')) styles += item.source;
  }
  browser = await chromium.launch({headless: true});
}, 30000);
afterAll(async () => {await browser?.close();}, 60000);

test.each(names)('%s imports the generated native module and opens only stored references', async name => {
  const page = await browser.newPage({viewport: {width: 1280, height: 800}, colorScheme: 'dark'});
  const errors = [], requests = [];
  page.on('pageerror', error => errors.push(error.message));
  try {
    await page.route('**/*', async route => {
      const request = route.request(), url = new URL(request.url());
      expect(url.origin).toBe('http://127.0.0.1:8077'); expect(request.method()).toBe('GET'); requests.push(url.pathname);
      if (url.pathname === '/') return route.fulfill({contentType: 'text/html', headers: {'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self'"},
        body: '<!doctype html><div id="root"></div><link rel="stylesheet" href="/fixture.css"><script type="module" src="/fixture.js"></script>'});
      if (url.pathname === '/fixture.js') return route.fulfill({contentType: 'text/javascript', body: script});
      if (url.pathname === '/fixture.css') return route.fulfill({contentType: 'text/css', body: styles});
      expect(url.pathname).toBe(`/api/assistant/cards/tool-${name.replaceAll('_', '-')}`);
      return route.fulfill({contentType: 'text/javascript', headers: {'X-Content-Type-Options': 'nosniff'}, body: await readFile(new URL(`${name}/card.js`, root), 'utf8')});
    });
    await page.goto(`http://127.0.0.1:8077/?card=${name}`);
    await browserExpect(page.getByRole('heading', {level: 5})).toHaveText(/^Cited .+ \(2\)$/);
    await page.getByRole('button', {name: 'Open source [7]', exact: true}).click();
    await browserExpect(page.getByLabel('Opened reference')).toHaveText('stored-reference');
    await page.getByRole('button', {name: 'Open source [12]', exact: true}).click();
    await browserExpect(page.getByLabel('Opened reference')).toHaveText('stored-value');
    if (name === 'inspect_object') {
      await page.getByRole('button', {name: 'Show in graph', exact: true}).click();
      await browserExpect(page.getByLabel('Graph object')).toHaveText('stored-object');
    }
    await browserExpect(page.locator('.assistant-tool-card')).toContainText(reference.quote);
    await browserExpect(page.locator('.assistant-tool-card script')).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    const directory = process.env.P4_CARDS_CAPTURE_DIR;
    for (const mode of ['dark', 'light']) {
      await page.emulateMedia({colorScheme: mode});
      if (directory) await page.screenshot({path: `${directory}/${name}-${mode}.png`, fullPage: true});
      const metrics = await page.locator('.assistant-tool-card').evaluate(card => {
        const luminance = color => color.match(/[\d.]+/g).slice(0, 3).map(Number).map(channel => {
          const value = channel / 255; return value <= .04045 ? value / 12.92 : ((value + .055) / 1.055) ** 2.4;
        }).reduce((sum, value, index) => sum + value * [.2126, .7152, .0722][index], 0);
        const contrast = element => {
          let background = element;
          while (background.parentElement && getComputedStyle(background).backgroundColor === 'rgba(0, 0, 0, 0)') background = background.parentElement;
          const text = luminance(getComputedStyle(element).color), fill = luminance(getComputedStyle(background).backgroundColor);
          return (Math.max(text, fill) + .05) / (Math.min(text, fill) + .05);
        };
        return {cardWidth: card.clientWidth, scrollWidth: card.scrollWidth,
          minimumContrast: Math.min(...[...card.querySelectorAll('button,th,td,caption')].map(contrast))};
      });
      console.info(JSON.stringify({name, mode, ...metrics}));
      expect.soft(metrics.scrollWidth, `${name} ${mode} overflows its card`).toBeLessThanOrEqual(metrics.cardWidth);
      expect.soft(metrics.minimumContrast, `${name} ${mode} text contrast`).toBeGreaterThanOrEqual(4.5);
    }
    const gap=page.getByText("This step's full results weren't saved; showing the request and cited sources.",{exact:true});
    // Contributions requires group_index, so its group 0 is a real choice; elsewhere 0 is a default.
    await browserExpect(page.locator('dl dt').filter({hasText:/^Group index$/})).toHaveCount(name==='contributions'?1:0);
    if(name==='contributions')await browserExpect(page.locator('dl div').filter({hasText:/^Group index0$/})).toBeVisible();
    await browserExpect(page.locator('dl dt').filter({hasText:/^Offset$/})).toHaveCount(0);
    await browserExpect(page.locator('tr').filter({hasText:/^Group index0$/})).toBeVisible();
    for(const [button,outcome] of [['Start step','started'],['Fail step','failed'],['Complete step','completed']]){
      await page.getByRole('button',{name:button,exact:true}).click();
      await browserExpect(gap).toHaveCount(outcome==='completed'?1:0);
      await browserExpect(page.getByText('Recorded failure reason',{exact:true})).toHaveCount(outcome==='failed'?1:0);
      if(directory&&name==='search_evidence')await page.screenshot({path:`${directory}/${name}-${outcome}-light.png`,fullPage:true});
    }
    await page.getByRole('button',{name:'Use explicit positions',exact:true}).click();
    await browserExpect(page.locator('dl div').filter({hasText:/^Group index4$/})).toBeVisible();
    await browserExpect(page.locator('dl div').filter({hasText:/^Offset4$/})).toBeVisible();
    expect(errors).toEqual([]);
    expect(requests).toEqual(['/', '/fixture.css', '/fixture.js', `/api/assistant/cards/tool-${name.replaceAll('_', '-')}`]);
  } finally {await page.close();}
}, 15000);
