import {chromium,expect as browserExpect,type Browser} from '@playwright/test';
import {afterAll,beforeAll,expect,it} from 'vitest';
import {bundle,sourcePath} from '../test/browserBuild';
let browser:Browser,script='';
beforeAll(async()=>{
  ({script}=await bundle(`
    import {createRoot} from 'react-dom/client';
    import {SessionContext} from '${sourcePath('api/session.ts')}';
    import {ChatRun} from '${sourcePath('assistant/ChatRun.tsx')}';
    import {answerSession,chatRunProps,chatTurn} from '${sourcePath('assistant/analyticalTestFixtures.ts')}';
    const run={id:'r1',question:'Find a source',status:'completed',mode:'evidence_search',created_at:'now',error:null,model:'',attempts:0,steps:[],
      result:{summary:'Recorded excerpt',findings:[{statement:'A source',kind:'source_assertion',citations:[{evidence_id:'E1',locator:'line 4',quote:'exact quotation'}]}],alternatives:[],gaps:[],next_steps:[],abstained:false}};
    const turn=chatTurn(run,{selected_objects:[{id:'o1',name:'Recorded object'}]});
    createRoot(document.getElementById('root')).render(<SessionContext.Provider value={answerSession}><output id="opened"/><output id="object"/>
      <ChatRun {...chatRunProps(turn)} onReference={ref=>document.getElementById('opened').textContent=JSON.stringify(ref)}
        onObject={id=>document.getElementById('object').textContent=id}/></SessionContext.Provider>);`));
  browser=await chromium.launch({headless:true});
},60000);
afterAll(async()=>{await browser?.close();}, 60000);
it('opens full cited references and graph-object tabs without the legacy modal',async()=>{
  // Given a completed search turn that cites one source and used one attached entity.
  const page=await browser.newPage();page.setDefaultTimeout(2000);
  try{
    await page.route('**/*',route=>{const url=new URL(route.request().url());expect(url.origin).toBe('http://127.0.0.1:8077');
      expect(route.request().method()).toBe('GET');
      if(url.pathname==='/api/sources/E1')return route.fulfill({json:{id:'E1',title:'Ledger',kind:'text',content:'exact quotation',occurred_at:'2026-10-12',
        locator:'Full record',version:1,source_label:''}});
      return route.fulfill(url.pathname==='/'?{contentType:'text/html',body:'<div id="root"></div><script type="module" src="/test.js"></script>'}:{contentType:'text/javascript',body:script});});
    await page.goto('http://127.0.0.1:8077');
    // When its source is opened from Sources, then the whole cited reference reaches the host.
    await page.getByText('Sources (1)',{exact:true}).click();
    await page.getByRole('button',{name:'Open evidence · line 4',exact:true}).click();
    await browserExpect(page.locator('#opened')).toContainText('exact quotation');
    // When the attached entity is inspected, then its id reaches the host.
    await page.getByRole('button',{name:'Inspect object: Recorded object',exact:true}).click();
    await browserExpect(page.locator('#object')).toHaveText('o1');
  }finally{await page.close();}
},15000);
