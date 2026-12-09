import {chromium} from '@playwright/test';
import {build} from 'vite';
import {z} from 'zod';
import {analyticalResult, answerSession} from './analyticalTestFixtures';

export async function exerciseAnalyticalReferenceActions(){
  const source=decodeURIComponent(new URL('./AnalyticalAnswer.tsx',import.meta.url).pathname);
  const session=decodeURIComponent(new URL('../api/session.ts',import.meta.url).pathname);
  const result=await build({configFile:false,envDir:false,logLevel:'error',esbuild:{jsx:'automatic'},
    plugins:[{name:'analytical-actions',resolveId:id=>id==='analytical-actions.tsx'?id:null,load:id=>id==='analytical-actions.tsx'?`
      import React from'react';import{createRoot}from'react-dom/client';import{AnalyticalAnswer}from'${source}';
      import{SessionContext}from'${session}';
      const actions={evidence:[],drafts:[]};function record(){document.getElementById('actions').textContent=JSON.stringify(actions)}
      createRoot(document.getElementById('root')).render(<SessionContext.Provider value={${JSON.stringify({...answerSession,signOut:undefined,refresh:undefined})}}>
        <output id="actions"/><AnalyticalAnswer result={${JSON.stringify(analyticalResult)}} canDraft
        onReference={reference=>{actions.evidence.push(reference.evidence_id);record()}} onPropose={draft=>{actions.drafts.push(draft);record()}}/>
      </SessionContext.Provider>);`:null}],
    build:{write:false,minify:false,rollupOptions:{input:'analytical-actions.tsx',output:{inlineDynamicImports:true}}}});
  if(!('output'in result))throw new Error('Missing action test bundle');
  const script=result.output.filter(item=>item.type==='chunk').map(item=>item.code).join('');
  const browser=await chromium.launch({headless:true});
  try{
    const page=await browser.newPage();const errors:string[]=[];page.on('pageerror',error=>errors.push(error.message));
    await page.route('**/*',route=>{
      const url=new URL(route.request().url());
      if(url.origin==='http://127.0.0.1:8077'&&route.request().method()==='GET'&&url.pathname==='/api/sources/E1')
        return route.fulfill({status:404,json:{detail:'Evidence not found'}});
      if(url.origin!=='http://127.0.0.1:8077'||route.request().method()!=='GET'||!['/','/test.js'].includes(url.pathname)){
        errors.push(`Forbidden action-test request ${url.pathname}`);return route.abort();
      }
      return route.fulfill(url.pathname==='/'?{contentType:'text/html',body:'<div id="root"></div><script type="module" src="/test.js"></script>'}:{contentType:'text/javascript',body:script});
    });
    await page.goto('http://127.0.0.1:8077');
    await page.getByText('Sources (3)',{exact:true}).click();
    await page.getByRole('button',{name:'Open evidence · Document page 2',exact:true}).click();
    await page.getByRole('button',{name:'Draft task from these sources',exact:true}).click();
    const proof=z.object({evidence_id:z.string(),quote:z.string().optional()});
    const actions=z.object({evidence:z.array(z.string()),drafts:z.array(z.object({action:z.string(),title:z.string(),proof:proof}))})
      .parse(JSON.parse(await page.locator('#actions').innerText()));
    return {...actions,errors};
  }finally{await browser.close();}
}
