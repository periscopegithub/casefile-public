import {chromium,expect as browserExpect,type Browser,type Page} from '@playwright/test';
import {afterAll,beforeAll,expect,it} from 'vitest';
import {bundle,sourcePath} from '../test/browserBuild';
import {analyticalTrace,analyticalResult,answerSession} from './analyticalTestFixtures';
import type {AnalyticalTrace} from './analyticalTrace';
let browser:Browser,script='',styles='';
beforeAll(async()=>{
  const code=await bundle(`
      import React,{useState}from'react';import{createRoot}from'react-dom/client';
      import{PersonalToolActivity}from'${sourcePath('assistant/ToolActivity.tsx')}';
      import{SessionContext}from'${sourcePath('api/session.ts')}';
      import'${sourcePath('styles/app.css')}';
      const data=JSON.parse(document.getElementById('fixture').textContent);
      const signedIn=${JSON.stringify({config:answerSession.config,session:answerSession.session})};
      function App(){const[visible,setVisible]=useState(true),[run,setRun]=useState(data.run),[token,setToken]=useState('owner');
       return <SessionContext.Provider value={{...signedIn,token,signOut(){},refresh(){}}}><button onClick={()=>setVisible(!visible)}>Toggle visibility</button><button onClick={()=>setRun({...run,status:'completed'})}>Finish</button>
       <button onClick={()=>setToken('next')}>Switch identity</button><output id="open"/>
       <button onClick={()=>setRun({...run,status:'failed'})}>Fail</button>
       <button onClick={()=>setRun({...run,status:'cancelled'})}>Cancel</button>
       <output id="views"/>
       <PersonalToolActivity scope={{conversationId:'c1',turnId:'t1',runId:'private-1'}} run={run} visible={visible}
        onOpen={ref=>document.getElementById('open').textContent=ref.id}
        onRunStep={step=>document.getElementById('views').textContent+=JSON.stringify(step)}/></SessionContext.Provider>}
      createRoot(document.getElementById('root')).render(<App/>);`);
  script=code.script;styles=code.css;
  browser=await chromium.launch({headless:true});
},60000);
afterAll(async()=>{await browser?.close();}, 60000);
// The recorded steps are the turn's outer <details>; each step row is a <details> inside it.
const steps=(page:Page)=>page.locator('#root > details');
const stepsSummary=(page:Page)=>page.locator('#root > details > summary');
const step=(page:Page)=>page.locator('#root > details > div > details');
const stepSummary=(page:Page)=>page.locator('#root > details > div > details > summary');
const cardBodies={
  valid:"return runtime.createElement('button',{onClick:()=>onOpen(references[0].reference)},'Runtime card source')",
  throw:"throw new Error('fixture crash')",
  view:"return runtime.createElement(runtime.Fragment,null,"
    +"runtime.createElement('button',{onClick:()=>onShowOnGraph({kind:'objects',ids:[]})},'Show nothing on graph'),"
    +"runtime.createElement('button',{onClick:()=>onShowOnGraph({kind:'objects',ids:['A'],layout:'force'})},'Arrange on graph'),"
    +"runtime.createElement('button',{onClick:()=>onShowOnGraph({kind:'objects',ids:['A']})},'Show A on graph'))",
};
async function mount(cardMode:'valid'|'throw'|'missing'|'old'|'view'='valid',status:'running'|'completed'='running',stepOutcome:'completed'|'started'='completed') {
  const page=await browser.newPage();page.setDefaultTimeout(3000);
  const requests:string[]=[];
  const first=analyticalTrace.tools[0];if(!first)throw new Error('Missing step');
  const trace:AnalyticalTrace={...analyticalTrace,outcome:status,tools:[{...first,outcome:stepOutcome,plugin:'harbor/tool-search-evidence',tool_version:cardMode==='old'?'analytical-tools-v4':'analytical-tools-v8'}]};
  await page.route('**/*',async route=>{
    const url=new URL(route.request().url());expect(url.origin).toBe('http://127.0.0.1:8077');expect(route.request().method()).toBe('GET');
    if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:`<div id="root"></div><script id="fixture" type="application/json">${JSON.stringify({run:{id:'private-1',mode:'personal',status,analytical_result:analyticalResult}}).replaceAll('<','\\u003c')}</script><link rel="stylesheet" href="/fixture-styles"><script type="module" src="/fixture.js"></script>`});
    if(url.pathname==='/fixture.js')return route.fulfill({contentType:'text/javascript',body:script});
    if(url.pathname==='/fixture-styles')return route.fulfill({contentType:'text/css',body:styles});
    if(url.pathname==='/api/assistant/cards/tool-search-evidence')return cardMode==='missing'?route.fulfill({status:404}):route.fulfill({contentType:'text/javascript',body:`export const plugin='harbor/tool-search-evidence';export const supportedToolVersions=['analytical-tools-v8'];export function Card({runtime,references,onOpen,onShowOnGraph}){${cardBodies[cardMode==='view'||cardMode==='throw'?cardMode:'valid']}}`});
    expect(url.pathname).toBe('/api/conversations/c1/turns/t1/trace');requests.push(route.request().headers().authorization??'');return route.fulfill({json:trace});
  });
  await page.addInitScript(()=>{
    const found:string[]=[];Object.assign(window,{liveRegions:found});
    new MutationObserver(records=>{for(const record of records)for(const node of record.addedNodes)if(node instanceof Element)
      for(const element of [node,...node.querySelectorAll('*')])if(element.matches('[role=status],[role=alert],[aria-live]:not([aria-live=off])'))found.push(element.outerHTML.slice(0,80));})
      .observe(document,{childList:true,subtree:true});
  });
  await page.goto('http://127.0.0.1:8077');
  return {page,requests,trace};
}
it.each(['failed','cancelled','interrupted'] as const)('labels and counts a started step when its running turn becomes %s',async outcome=>{
  const {page,requests,trace}=await mount('old','running','started');
  try{
    await browserExpect(stepSummary(page)).toHaveText('1. search_evidence · Running');
    trace.outcome=outcome;
    await page.getByRole('button',{name:outcome==='cancelled'?'Cancel':'Fail',exact:true}).click();
    await browserExpect.poll(()=>requests.length).toBe(2);
    await browserExpect(steps(page)).not.toHaveAttribute('open');
    await stepsSummary(page).click();
    await browserExpect(stepSummary(page)).toHaveText(`1. search_evidence · Not finished (turn ${outcome})`,{timeout:1000});
    await browserExpect(stepsSummary(page)).toHaveText('Searched evidence 1× · 1 not finished');
    await stepSummary(page).click();
    await browserExpect(page.getByText("This step's full results weren't saved; showing the request and cited sources.",{exact:true})).toHaveCount(0);
  }finally{await page.close();}
});
it.each(['valid','missing'] as const)('adds no live region while a running turn loads its steps and a %s card',async mode=>{
  // Given a running turn, whose steps open by themselves; the transcript's one announcer reports the turn.
  const {page}=await mount(mode);
  try{
    // When its recorded steps and the step's card load.
    await browserExpect(page.getByText(mode==='valid'?'Runtime card source':'Card unavailable. Showing the recorded fields.')).toBeVisible();
    // Then nothing inside the turn was announced on the way.
    expect(await page.evaluate(()=>Reflect.get(window,'liveRegions'))).toEqual([]);
  }finally{await page.close();}
});
it('loads a completed answer summary without expanding or polling its trace',async()=>{
  const {page,requests}=await mount('old','completed');
  try{
    await browserExpect(stepsSummary(page)).toHaveText('Searched evidence 1×');
    await browserExpect(steps(page)).not.toHaveAttribute('open');
    expect(requests).toHaveLength(1);
    await page.waitForTimeout(3200);expect(requests).toHaveLength(1);
  }finally{await page.close();}
},10000);
it('expands a row directly to its runtime card and isolates throwing, missing and old cards',async()=>{
  for(const mode of ['valid','throw','missing','old'] as const){
    const {page}=await mount(mode);
    try{
      await browserExpect(step(page)).toHaveAttribute('open','');
      if(mode==='valid'){
        await page.getByRole('button',{name:'Runtime card source'}).click();
        await browserExpect(page.locator('#open')).toHaveText('evidence-hash');
      }else{
        await browserExpect(page.getByText("This step's full results weren't saved; showing the request and cited sources.",{exact:true})).toBeVisible();
        if(mode!=='old')await browserExpect(page.getByText('Card unavailable. Showing the recorded fields.')).toBeVisible();
      }
      await page.getByRole('button',{name:'Finish',exact:true}).click();
      await browserExpect(steps(page)).not.toHaveAttribute('open');
    }finally{await page.close();}
  }
},20000);
it('pauses private trace reads when hidden, resumes on show and clears on identity change',async()=>{
  const {page,requests}=await mount('old');
  try{
    await browserExpect(step(page)).toBeVisible();
    await page.getByRole('button',{name:'Toggle visibility'}).click();
    const count=requests.length;await page.waitForTimeout(3200);expect(requests).toHaveLength(count);
    await page.getByRole('button',{name:'Toggle visibility'}).click();
    await browserExpect.poll(()=>requests.length).toBe(count+1);
    await page.getByRole('button',{name:'Switch identity'}).click();
    await browserExpect.poll(()=>requests.at(-1)).toBe('Bearer next');
    const beforeFinish=requests.length;
    await page.getByRole('button',{name:'Finish',exact:true}).click();
    await browserExpect.poll(()=>requests.length).toBe(beforeFinish+1);
  }finally{await page.close();}
},15000);
it('passes up only a graph view the graph accepts, and says so when a card offers one it would refuse',async()=>{
  // Given a completed step whose card offers graph views.
  const {page}=await mount('view','completed');
  try{
    await stepsSummary(page).click();
    await stepSummary(page).click();
    // When the user clicks a view the graph would refuse.
    for(const name of ['Show nothing on graph','Arrange on graph']){
      await page.getByRole('button',{name,exact:true}).click();
      // Then the card says so, and nothing reaches the app.
      await browserExpect(page.getByRole('alert')).toHaveText('This graph view is unavailable.');
      await browserExpect(page.locator('#views')).toHaveText('');
    }
    // When the user then clicks a view the graph accepts, it reaches the app once as a co-pilot step and the notice goes.
    await page.getByRole('button',{name:'Show A on graph',exact:true}).click();
    await browserExpect(page.locator('#views')).toHaveText(JSON.stringify({label:'Show 1 object on graph',action:'open_graph',params:{object_ids:['A']}}));
    await browserExpect(page.getByRole('alert')).toHaveCount(0);
    expect(await page.evaluate(()=>document.activeElement?.textContent)).toBe('Show A on graph');
  }finally{await page.close();}
},15000);
