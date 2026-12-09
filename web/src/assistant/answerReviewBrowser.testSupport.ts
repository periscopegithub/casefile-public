import {chromium} from '@playwright/test';
import type {Page} from '@playwright/test';
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import {build} from 'vite';
import {sourcePath} from '../test/browserBuild';

export const literalExcerpt = '<redacted>\n*approved* by J_Smith_\n[x](https://example.test/source)';
export async function captureAnswerReview(page: Page, item: number, state: string) {
  const directory: unknown = import.meta.env.ASSISTANT_REVIEW_CAPTURE_DIR;
  if (typeof directory === 'string' && directory) await page.screenshot({path: `${directory}/your-item-${item}/${state}.png`, fullPage: true});
}
const modelText = '# Heading\n\n*approved* by J_Smith_\n\n[Read more](https://example.test/source)\n\nKnown [[evidence-hash]], repeated [[evidence-hash]], unknown [[missing]].\n\n<script>alert(1)</script>\n\n| A | B |\n|---|---|\n| one | two |';
export const sourceQuote = '核准 <redacted>';
export function sourceBody(source: string): string {
  return source === 'duplicate' ? `${sourceQuote}\nMiddle context\n${sourceQuote}` : `Before\n${sourceQuote}\nAfter`;
}
const STYLES = '/answer-review-styles';
const entryId = 'answer-review.tsx';

// Its own build, not test/browserBuild.bundle: the Markdown chunk must stay a separate file the page can hold or fail.
export async function answerReviewBrowser() {
  const result = await build({configFile: false, envDir: false, logLevel: 'error', root: sourcePath('..'),
    plugins: [react(), tailwindcss(), {name: 'answer-review', resolveId: id => id === entryId ? id : null,
      load: id => id === entryId ? `
        import {useState} from 'react'; import {createRoot} from 'react-dom/client';
        import {MemoryRouter} from 'react-router';
        import {SessionContext} from '${sourcePath('api/session.ts')}';
        import {answerRenderer} from '${sourcePath('assistant/registry.tsx')}';
        import {AnalyticalAnswer} from '${sourcePath('assistant/AnalyticalAnswer.tsx')}';
        import {SourcePane} from '${sourcePath('assistant/SourcePane.tsx')}';
        import {analyticalResult, answerSession} from '${sourcePath('assistant/analyticalTestFixtures.ts')}';
        import '${sourcePath('styles/app.css')}';
        const literal=${JSON.stringify(literalExcerpt)},modelText=${JSON.stringify(modelText)},quote=${JSON.stringify(sourceQuote)};
        const result={summary:literal,abstained:false,findings:[{statement:literal,kind:'source_assertion',citations:[
          {evidence_id:'E1',locator:'lines 1–3',quote:literal}]}],alternatives:[literal],gaps:[literal],next_steps:[literal]};
        const run={id:'r1',question:'Read the record',status:'completed',mode:'evidence_search',created_at:'2026-10-12',
          error:null,model:'',attempts:0,steps:[],result};
        const params=new URLSearchParams(location.search),sourceMode=params.get('source');
        const evidenceOf=reference=>reference.kind==='evidence'?reference.evidence_id:reference.id;
        function App(){const[model,setModel]=useState(false),[opened,setOpened]=useState('');
          const mode=params.has('live')?'live':'evidence_search',Answer=answerRenderer(mode);
          return <main><button onClick={()=>setModel(true)}>Show AI answer</button><output aria-label="Opened source">{opened}</output>
            <div className="assistant relative" style={{width:400,height:640,maxWidth:'100%',padding:16}}>
            {sourceMode?<SourcePane tabs={[{key:'record',label:'Synthetic evidence'}]} activeKey="record" visible
              content={{kind:'reference',reference:{kind:'evidence',id:'r1',evidence_id:'E1',locator:'Record line',quote}}}
              onSelect={()=>{}} onCloseTab={()=>{}} onHide={()=>{}} onRunStep={()=>{}} onSummary={()=>{}}/>
            :model?<AnalyticalAnswer result={{...analyticalResult,interpretation:modelText,claims:[],limitations:[]}}
              canDraft={false} onReference={reference=>setOpened(reference.id)} onPropose={()=>{}}/>
            :<Answer run={{...run,mode,result:mode==='live'?{...result,summary:modelText}:result}}
              canDraft={false} historyOnly onReference={reference=>setOpened(evidenceOf(reference))} onPropose={()=>{}}/>}</div></main>}
        createRoot(document.getElementById('root')).render(<SessionContext.Provider value={answerSession}>
          <MemoryRouter><App/></MemoryRouter></SessionContext.Provider>);` : null}],
    build: {write: false, minify: false, assetsInlineLimit: () => true, rollupOptions: {input: entryId}}});
  if (!('output' in result)) throw new Error('Missing answer review fixture');
  const scripts = new Map<string, string>(result.output.flatMap(item => item.type === 'chunk' ? [[`/${item.fileName}`, item.code] as const] : []));
  // Fonts are inlined, so the stylesheet is the only emitted asset.
  const styles = result.output.flatMap(item => item.type === 'asset' ? [String(item.source)] : []).join('\n');
  const entry = result.output.find(item => item.type === 'chunk' && item.isEntry);
  if (!entry) throw new Error('Missing answer review entry');
  const entryFile = entry.fileName;
  const markdownFiles = new Set(result.output.filter(item => item.type === 'chunk' && !item.isEntry &&
    Object.keys(item.modules).some(id => id.includes('/react-markdown/'))).map(item => `/${item.fileName}`));
  const browser = await chromium.launch({headless: true});
  async function mount(page: Page, options: {readonly query?: string; readonly markdown?: 'hold' | 'fail'} = {}) {
    const errors: string[] = [], outbound: string[] = [], markdownRequests: string[] = [], sourceReads: string[] = [];
    let release = () => {};
    const gate = new Promise<void>(resolve => {release = resolve;});
    const source = new URLSearchParams(options.query ?? '').get('source');
    page.setDefaultTimeout(3000);
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', async route => {
      const request = route.request(), url = new URL(request.url());
      if (url.origin !== 'http://127.0.0.1:8077' || request.method() !== 'GET') {
        outbound.push(url.href); return route.abort();
      }
      if (url.pathname === '/') return route.fulfill({contentType: 'text/html',
        headers: {'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src data:; img-src 'none'"},
        body: `<!doctype html><html lang="en" class="dark"><head><title>Answer review fixture</title><link rel="stylesheet" href="${STYLES}"></head><body><div id="root"></div><script type="module" src="/${entryFile}"></script></body></html>`});
      if (url.pathname === STYLES) return route.fulfill({contentType: 'text/css', body: styles});
      // The answers read each cited source for its label; an empty label names no source.
      if (url.pathname === '/api/sources/E1') {
        sourceReads.push(url.pathname);
        return route.fulfill({json: {id: 'E1', title: 'Synthetic evidence', kind: 'text', content: sourceBody(source ?? 'unique'),
          occurred_at: '2026-10-12', locator: 'Full record', version: 1, source_label: '', sha256: 'fixture-digest'}});
      }
      if (markdownFiles.has(url.pathname)) {
        markdownRequests.push(url.pathname);
        if (options.markdown === 'hold') await gate;
        if (options.markdown === 'fail') return route.abort('failed');
      }
      const script = scripts.get(url.pathname);
      if (script === undefined) {outbound.push(url.href); return route.abort();}
      return route.fulfill({contentType: 'text/javascript', body: script});
    });
    await page.goto(`http://127.0.0.1:8077/${options.query ?? ''}`, {waitUntil: 'domcontentloaded'});
    return {errors, outbound, markdownRequests, sourceReads, release};
  }
  return {browser, mount};
}

export async function themeColor(page: Page, token: string): Promise<string> {
  return page.evaluate(name => {
    const probe = document.createElement('div');
    probe.style.backgroundColor = `var(${name})`;
    document.body.append(probe);
    const color = getComputedStyle(probe).backgroundColor;
    probe.remove();
    return color;
  }, token);
}
