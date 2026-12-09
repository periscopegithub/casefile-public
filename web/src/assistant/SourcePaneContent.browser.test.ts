import {chromium, expect as browserExpect} from '@playwright/test';
import type {Browser,Page,Route} from '@playwright/test';
import {afterAll,beforeAll,expect,test} from 'vitest';
import {presentation} from '../shell/shellTestSupport';
import {bundle,sourcePath} from '../test/browserBuild';
import {analyticalTrace} from './analyticalTestFixtures';

const STYLES='/source-content-styles';
let browser:Browser,script='',styles='';
beforeAll(async()=>{
  ({script,css:styles}=await bundle(`
    import {useState} from 'react'; import {createRoot} from 'react-dom/client';
    import {MemoryRouter} from 'react-router';
    import {SessionContext} from '${sourcePath('api/session.ts')}';
    import {AssistantLayers} from '${sourcePath('assistant/AssistantLayers.tsx')}';
    import {SourcePane} from '${sourcePath('assistant/SourcePane.tsx')}';
    import {analyticalResult,answerSession} from '${sourcePath('assistant/analyticalTestFixtures.ts')}';
    import '${sourcePath('styles/app.css')}';
    const mode=new URLSearchParams(location.search).get('mode');
    function App(){const[next,setNext]=useState(false),[visible,setVisible]=useState(true),[token,setToken]=useState('fixture-member'),[graph,setGraph]=useState(''),[summaries,setSummaries]=useState([]);
      const content=mode==='object'?{kind:'object',objectId:next?'next-object':'object/one'}:mode==='trace'?{kind:'trace',target:{sequence:2,scope:{conversationId:'conversation/id',turnId:next?'next-turn':'turn/one',runId:next?'private-2':'private-1'}}}:mode==='unavailable'?{kind:'unavailable'}:{kind:'reference',reference:analyticalResult.references.find(ref=>ref.kind===mode)};
      return <SessionContext.Provider value={{...answerSession,token}}><MemoryRouter>
        <main style={{position:'fixed',left:0,top:0,right:400,bottom:0}}>Screen
          <button onClick={()=>setNext(true)}>Next target</button><button onClick={()=>setToken('other-member')}>Change identity</button>
          <button onClick={()=>setVisible(!visible)}>Toggle source</button><output aria-label="Graph target">{graph}</output>
          <output aria-label="Summary targets">{summaries.join('|')}</output></main>
        <AssistantLayers aria-label="Co-pilot conversation" style={{position:'fixed',top:0,right:0,bottom:0,width:400}}>
          <SourcePane tabs={[{key:'record',label:'Stored record'}]} activeKey="record" content={content} visible={visible}
            onSelect={()=>{}} onCloseTab={()=>{}} onHide={()=>setVisible(false)} onRunStep={input=>setGraph(input.params.object_ids.join(','))}
            onSummary={(id,run)=>setSummaries(items=>[...items,id+':'+run])}/>
        </AssistantLayers></MemoryRouter></SessionContext.Provider>;}
    createRoot(document.getElementById('root')).render(<App/>);`));
  browser=await chromium.launch({headless:true});
},60000);
afterAll(async()=>{await browser?.close();}, 60000);

const object={object:{id:'object/one',type_id:'person',version:4,name:'Current object name',description:'Current catalog description',
  properties:{count:0,flag:false,empty:null}},
  definition:{id:'person',label:'Person',properties:[{name:'count',label:'Count',kind:'number'},{name:'flag',label:'Flag',kind:'boolean'},
    {name:'empty',label:'Empty',kind:'string'}]},assertions:[],source_labels:{}};
async function mount(page:Page,mode:string){
  page.setDefaultTimeout(2500);const requests:{path:string;authorization:string}[]=[],held:Route[]=[];
  await page.route('**/*',async route=>{
    const request=route.request(),url=new URL(request.url());expect(url.origin).toBe('http://127.0.0.1:8077');expect(request.method()).toBe('GET');
    if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:`<!doctype html><html lang="en" class="dark"><head><title>Source content fixture</title><link rel="stylesheet" href="${STYLES}"></head><body><div id="root"></div><script type="module" src="/test.js"></script></body></html>`});
    if(url.pathname==='/test.js')return route.fulfill({contentType:'text/javascript',body:script});
    if(url.pathname===STYLES)return route.fulfill({contentType:'text/css',body:styles});
    if(url.pathname==='/api/presentation')return route.fulfill({json:presentation});
    requests.push({path:url.pathname,authorization:request.headers().authorization??''});
    if(url.pathname.endsWith('/next-object')||url.pathname.includes('/next-turn/')||request.headers().authorization==='Bearer other-member'){held.push(route);return;}
    if(mode==='object'){expect(url.pathname).toBe('/api/objects/object%2Fone');return route.fulfill({json:object});}
    if(mode==='trace'){
      expect(url.pathname).toBe('/api/conversations/conversation%2Fid/turns/turn%2Fone/trace');
      return route.fulfill({json:{...analyticalTrace,tools:[...analyticalTrace.tools,{...analyticalTrace.tools[0],sequence:2,call:{...analyticalTrace.tools[0]?.call,query:'Exact second call'}}]}});
    }
    expect(mode).toBe('source');expect(url.pathname).toMatch(/^\/api\/datasets\/[^/]+\/uploads\/[^/]+\/source$/);
    return route.fulfill({contentType:'text/plain',body:'Original upload bytes'});
  });
  await page.goto(`http://127.0.0.1:8077/?mode=${mode}`);
  return {pane:page.getByRole('complementary',{name:'Source pane',exact:true}),requests,held};
}

test.each(['summary','comparison'])('opens exact stored %s run IDs in Summaries without loading newer values',async mode=>{
  // Given a calculated summary or comparison reference in the source pane.
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  try{
    const {pane,requests}=await mount(page,mode);
    await browserExpect(pane.getByRole('heading',{name:mode==='summary'?'Calculated summary':'Calculated comparison',exact:true})).toBeVisible({timeout:1500});
    await browserExpect(pane).toContainText('9007199254740993.0100');await browserExpect(pane).toContainText('minor units');
    // When each Open in Summaries is clicked, then it names the stored run ids and nothing is read.
    for(const button of await pane.getByRole('button',{name:/Open in Summaries/}).all())await button.click();
    await browserExpect(page.getByLabel('Summary targets')).toHaveText(mode==='summary'?'balances:run-1':'balances:run-1|balances:run-2');
    expect(requests).toEqual([]);
  }finally{await page.close();}
});

test('source rows preserve exact provenance and download the authorized original upload',async()=>{
  // Given a cited source row.
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  try{
    const {pane,requests}=await mount(page,'source');
    await browserExpect(pane).toContainText('Source SHA-256');
    // When its original upload is downloaded, then one request with the reader's token fetches it.
    const [download]=await Promise.all([page.waitForEvent('download'),pane.getByRole('button',{name:/Download original upload/}).click()]);
    expect(download.suggestedFilename()).toBe('raw_upload-original.txt');expect(requests).toHaveLength(1);
    expect(requests[0]?.authorization).toBe('Bearer fixture-member');
  }finally{await page.close();}
});

test('reads the exact private trace scope and displays only the selected call with turn usage',async()=>{
  // Given a trace tab for call 2 of a private turn.
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  try{
    const {pane,requests}=await mount(page,'trace');
    // Then only that call shows, with the whole turn's usage and no hidden reasoning.
    await browserExpect(pane.getByText('Call 2 · search_evidence · completed',{exact:true})).toBeVisible();
    await pane.getByText('Call 2 · search_evidence · completed',{exact:true}).click();
    await browserExpect(pane).toContainText('Exact second call');await browserExpect(pane).not.toContainText('Call 1');
    await browserExpect(pane).toContainText('168 tokens');await browserExpect(pane).toContainText('No hidden reasoning');
    expect(requests).toEqual([{path:'/api/conversations/conversation%2Fid/turns/turn%2Fone/trace',authorization:'Bearer fixture-member'}]);
  }finally{await page.close();}
});

test('labels the authorized object as current, keeps zero and false properties, leaves out empty ones and sends its exact graph ID',async()=>{
  // Given an entity tab whose properties are 0, false and null.
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  try{
    const {pane,requests}=await mount(page,'object');
    // Then it is labelled as the current view, 0 and false show, and the empty property is left out.
    await browserExpect(pane).toContainText('Current object name');await browserExpect(pane).toContainText('Current view, not a historical snapshot');
    await browserExpect(pane.locator('dt')).toHaveText(['Count','Flag']);await browserExpect(pane.locator('dd')).toHaveText(['0','false']);
    await browserExpect(pane.getByRole('link',{name:'Open entity',exact:true})).toBeVisible();
    // When Show in graph is clicked, then the step names the exact entity id.
    await pane.getByRole('button',{name:'Show in graph',exact:true}).click();await browserExpect(page.getByLabel('Graph target')).toHaveText('object/one');
    expect(requests).toEqual([{path:'/api/objects/object%2Fone',authorization:'Bearer fixture-member'}]);
  }finally{await page.close();}
});

test.each(['trace','object'])('discards the prior %s body immediately when the target changes within the same tab',async mode=>{
  // Given a loaded trace or entity tab.
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  try{
    const {pane,held}=await mount(page,mode),old=mode==='trace'?'model-b':'Current object name';
    await browserExpect(pane).toContainText(old);
    // When the target changes and its read is still pending, then the old body is gone at once.
    await page.getByRole('button',{name:'Next target',exact:true}).click();
    await browserExpect.poll(()=>held.length).toBe(1);
    await browserExpect(pane).not.toContainText(old);await browserExpect(pane.getByRole('status')).toBeVisible();
    await page.getByRole('button',{name:'Toggle source',exact:true}).click();await browserExpect(pane).toHaveCount(0);
  }finally{await page.close();}
});
