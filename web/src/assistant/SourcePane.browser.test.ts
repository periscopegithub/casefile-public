import {chromium, expect as browserExpect} from '@playwright/test';
import type {Browser, Page} from '@playwright/test';
import {afterAll, beforeAll, expect, test} from 'vitest';
import {bundle, sourcePath} from '../test/browserBuild';
import {themeColor} from './answerReviewBrowser.testSupport';
import {separationNotice} from './referenceText';

const quote = '<script>Exact cited passage</script>';
const fullText = `${'Earlier record line\n'.repeat(90)}${quote}\nTrailing stored context`;
const STYLES = '/source-pane-styles';
const sourceDocument = {id: 'e-one', title: 'Stored evidence title', kind: 'text', content: fullText, occurred_at: '2026-10-01',
  locator: 'Full record', version: 3, source_label: 'Stored source', sha256: 'stored-digest'};
let browser: Browser, script = '', styles = '';
beforeAll(async () => {
  ({script, css: styles} = await bundle(`
    import {useState} from 'react'; import {createRoot} from 'react-dom/client';
    import {SessionContext} from '${sourcePath('api/session.ts')}';
    import {AssistantLayers} from '${sourcePath('assistant/AssistantLayers.tsx')}';
    import {SourcePane} from '${sourcePath('assistant/SourcePane.tsx')}';
    import {answerSession} from '${sourcePath('assistant/analyticalTestFixtures.ts')}';
    import '${sourcePath('styles/app.css')}';
    const mode=new URLSearchParams(location.search).get('mode');
    const reference={kind:'evidence',id:'ref-one',evidence_id:'e-one',locator:'Page 12',quote:mode==='unmatched'?'Different recorded passage':${JSON.stringify(quote)}};
    const content=mode==='overflow'?{kind:'evidence-step',step:{tool:'search_evidence',summary:'Searched the ledger',evidence_ids:['e-one']},
      references:[{...reference,quote:${JSON.stringify(fullText)}}]}:{kind:'reference',reference};
    const initialTabs=[{key:'evidence',label:'Evidence one'},{key:'other',label:'Other source'},...(mode==='focus'?[{key:'third',label:'Third source'}]:Array.from({length:20},(_,i)=>({key:'extra'+i,label:'Additional long source '+i})))];
    function App(){const[visible,setVisible]=useState(false),[active,setActive]=useState('evidence'),[closed,setClosed]=useState(''),[sourceTabs,setSourceTabs]=useState(mode==='focus-final'?initialTabs.slice(0,1):mode==='overflow'?initialTabs.slice(0,2):initialTabs);
      function closeTab(key){const index=sourceTabs.findIndex(tab=>tab.key===key),remaining=sourceTabs.filter(tab=>tab.key!==key);
        setClosed(key);setSourceTabs(remaining);if(active===key)setActive(remaining[Math.min(index,remaining.length-1)]?.key??'');if(!remaining.length)setVisible(false);}
      return <><main style={{position:'fixed',left:0,top:0,right:mode==='overflow'?320:400,bottom:0}}>Screen
          <button onClick={()=>setVisible(true)}>Open source</button>
          {mode==='overflow'&&<button onClick={()=>{setSourceTabs(items=>[...items,{key:'third',label:'Third source'}]);setActive('third');}}>Add third source</button>}
          <output aria-label="Closed">{closed}</output></main>
        <AssistantLayers aria-label="Co-pilot conversation" onClose={()=>setClosed('panel')}
          style={{position:'fixed',top:0,right:0,bottom:0,width:mode==='overflow'?320:400}}>
          <SourcePane tabs={sourceTabs} activeKey={active} content={content} visible={visible}
            onSelect={setActive} onCloseTab={closeTab} onHide={()=>setVisible(false)} onRunStep={()=>{}} onSummary={()=>{}}/>
        </AssistantLayers></>;}
    createRoot(document.getElementById('root')).render(<SessionContext.Provider value={{...answerSession,token:'fixture-member'}}><App/></SessionContext.Provider>);`));
  browser=await chromium.launch({headless:true});
},60000);
afterAll(async()=>{await browser?.close();}, 60000);

async function mount(page:Page,mode='') {
  page.setDefaultTimeout(2500);
  const downloads:string[]=[],reads:string[]=[];
  await page.route('**/*',async route=>{
    const request=route.request(),url=new URL(request.url());
    expect(url.origin).toBe('http://127.0.0.1:8077');expect(request.method()).toBe('GET');
    if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:`<!doctype html><html lang="en" class="dark"><head><title>Source pane fixture</title><link rel="stylesheet" href="${STYLES}"></head><body><div id="root"></div><script type="module" src="/test.js"></script></body></html>`});
    if(url.pathname==='/test.js')return route.fulfill({contentType:'text/javascript',body:script});
    if(url.pathname===STYLES)return route.fulfill({contentType:'text/css',body:styles});
    expect(request.headers().authorization).toBe('Bearer fixture-member');
    if(url.pathname==='/api/sources/e-one'){
      reads.push(url.pathname);
      return mode==='missing'?route.fulfill({status:404,json:{detail:'Evidence not found'}}):route.fulfill({json:sourceDocument});
    }
    downloads.push(url.pathname);
    expect(url.pathname).toBe('/api/evidence/e-one/download');
    return route.fulfill({contentType:'text/plain',body:'Original stored bytes'});
  });
  await page.goto(`http://127.0.0.1:8077/?mode=${mode}`);
  await page.getByRole('button',{name:'Open source',exact:true}).click();
  const pane=page.getByRole('complementary',{name:'Source pane'});
  return {pane,body:pane.getByRole('tabpanel'),text:pane.getByRole('tabpanel').locator('pre').last(),downloads,reads};
}

test('shows full supplied evidence with exact escaped quote highlighted and scrolled into view',async()=>{
  // Given a cited passage that appears once, far down a long source.
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  try {
    const {pane,body,text,downloads,reads}=await mount(page);
    // Then the whole source shows with the escaped quote highlighted inside the visible body.
    await browserExpect(pane).toBeVisible();
    await browserExpect(text).toHaveText(fullText);
    await browserExpect(pane.locator('mark')).toHaveText(quote);
    await browserExpect(pane.locator('script')).toHaveCount(0);
    const mark=await pane.locator('mark').boundingBox(),box=await body.boundingBox();
    expect(mark&&box&&mark.y>=box.y&&mark.y+mark.height<=box.y+box.height).toBe(true);
    await browserExpect(pane).toContainText('stored-digest');
    expect(downloads).toEqual([]);expect(reads).toEqual(['/api/sources/e-one']);
  } finally {await page.close();}
});

test('heads the source body with the full separation notice and distinguishes supplied evidence metadata from a historical snapshot',async()=>{
  // Given the source pane open on a cited source.
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  try {
    const {pane,body}=await mount(page);
    // Then the body starts with the separation notice and says the source is shown as it is now.
    await browserExpect(pane).toBeVisible();
    expect(await body.locator('p').first().textContent()).toBe(separationNotice);
    await browserExpect(pane).toContainText('not as a preserved snapshot of the cited turn');
    await browserExpect(pane).toContainText('Stored source');
  } finally {await page.close();}
});

test('downloads original evidence through the authorized helper without changing the recorded text',async()=>{
  // Given the source pane open on a text source.
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  try {
    const {pane,text,downloads}=await mount(page);
    // When its original is downloaded.
    const [download]=await Promise.all([page.waitForEvent('download'),pane.getByRole('button',{name:'Download original text',exact:true}).click()]);
    // Then the file comes from the evidence download route and the text shown is unchanged.
    expect(download.suggestedFilename()).toBe('e-one.txt');
    expect(downloads).toEqual(['/api/evidence/e-one/download']);
    await browserExpect(text).toHaveText(fullText);
  } finally {await page.close();}
});

test('preserves a cited excerpt but never invents a match when full evidence is unmatched',async()=>{
  // Given a cited quote that is not in the source text.
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  try {
    const {pane,downloads}=await mount(page,'unmatched');
    // Then nothing is highlighted, the excerpt is kept and the pane says why.
    await browserExpect(pane.locator('mark')).toHaveCount(0);
    await browserExpect(pane).toContainText('Different recorded passage');
    await browserExpect(pane.getByRole('status')).toBeVisible();
    expect(downloads).toEqual([]);
  } finally {await page.close();}
});

test('never shows the recorded quote when the cited source is not in the viewer\'s workspace',async()=>{
  // Given a cited source the reader cannot read (404).
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  try {
    const {pane,downloads}=await mount(page,'missing');
    // Then the pane says it is unavailable and shows no part of the quote.
    await browserExpect(pane.getByRole('status')).toHaveText('This source is unavailable');
    await browserExpect(pane).not.toContainText(quote);
    expect(downloads).toEqual([]);
  } finally {await page.close();}
});

test('keeps unlimited tabs in a keyboard-operable horizontal strip separate from vertical source scrolling',async()=>{
  // Given 22 open source tabs.
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  try {
    const {pane,body}=await mount(page),tabs=pane.getByRole('tablist');
    await browserExpect(tabs.getByRole('tab')).toHaveCount(22);
    // When ArrowRight moves along the strip, then the next tab is selected and focused.
    await pane.getByRole('tab',{name:'Evidence one',exact:true}).press('ArrowRight');
    await browserExpect(pane.getByRole('tab',{name:'Other source',exact:true})).toHaveAttribute('aria-selected','true');
    await browserExpect(pane.getByRole('tab',{name:'Other source',exact:true})).toBeFocused();
    // And scrolling the body leaves the strip in place, while the strip scrolls sideways.
    const before=await tabs.boundingBox();
    await body.evaluate(element=>{element.scrollTop=0;});
    expect(await tabs.boundingBox()).toEqual(before);
    expect(await tabs.evaluate(element=>element.scrollWidth>element.clientWidth)).toBe(true);
    await pane.getByRole('button',{name:'Close Other source',exact:true}).click();
    await browserExpect(page.getByLabel('Closed')).toHaveText('other');
  } finally {await page.close();}
});

test('source-layer Escape ignores composition, hides only the pane and restores its opener',async()=>{
  // Given the source pane open inside the co-pilot's keyboard layers.
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  try {
    const {pane}=await mount(page);
    // When Escape arrives while composing, then the pane stays.
    await pane.dispatchEvent('keydown',{key:'Escape',isComposing:true,bubbles:true});await browserExpect(pane).toBeVisible();
    await pane.dispatchEvent('keydown',{key:'Escape',keyCode:229,bubbles:true});await browserExpect(pane).toBeVisible();
    // When a real Escape arrives, then only the pane closes and focus returns to its opener.
    await pane.press('Escape');await browserExpect(pane).toHaveCount(0);
    await browserExpect(page.getByRole('button',{name:'Open source',exact:true})).toBeFocused();
    await browserExpect(page.getByLabel('Closed')).toHaveText('');
  } finally {await page.close();}
});

test.each(['visible','reopened'])('reveals the newly active third tab and its Close control in a 320px %s pane without moving the screen or source body',async phase=>{
  // Given a 320px co-pilot pane with two source tabs over a long recorded step.
  const page=await browser.newPage({viewport:{width:1280,height:900}});
  try{
    const {pane,body}=await mount(page,'overflow'),strip=pane.getByRole('tablist');
    await browserExpect(pane.getByRole('region',{name:'Cited sources'})).toContainText('Trailing stored context');
    expect((await pane.boundingBox())?.width).toBe(320);
    const screenBefore=await page.locator('main').boundingBox(),paneBefore=await pane.boundingBox();
    const scroll=phase==='visible'?400:0;
    await body.evaluate((element,value)=>{element.scrollTop=value;},scroll);
    if(phase==='reopened')await pane.getByRole('button',{name:'Hide sources',exact:true}).click();
    // When a third source is added and becomes active.
    await page.getByRole('button',{name:'Add third source',exact:true}).click();
    if(phase==='reopened')await page.getByRole('button',{name:'Open source',exact:true}).click();
    // Then its tab and Close control are inside the strip, and nothing else moves.
    const active=pane.getByRole('tab',{name:'Third source',exact:true});
    await browserExpect(active).toHaveAttribute('aria-selected','true');
    const groupBox=await active.locator('..').boundingBox(),stripBox=await strip.boundingBox();
    if(!groupBox||!stripBox)throw new Error('Missing tab group or strip bounds');
    expect(groupBox.x).toBeGreaterThanOrEqual(stripBox.x-.5);
    expect(groupBox.x+groupBox.width).toBeLessThanOrEqual(stripBox.x+stripBox.width+.5);
    expect(await body.evaluate(element=>element.scrollTop)).toBe(scroll);
    expect(await page.locator('main').boundingBox()).toEqual(screenBefore);
    expect(await pane.boundingBox()).toEqual(paneBefore);
    if(phase==='visible')await browserExpect(page.getByRole('button',{name:'Add third source',exact:true})).toBeFocused();
  }finally{await page.close();}
});

test.each([
  {action:'Delete',closing:'Other source',survivor:'Third source'},
  {action:'close button',closing:'Other source',survivor:'Third source'},
  {action:'Delete',closing:'Third source',survivor:'Other source'},
  {action:'close button',closing:'Third source',survivor:'Other source'},
])('focuses $survivor when the selected $closing tab is removed with $action',async({action,closing,survivor})=>{
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  try{
    const {pane}=await mount(page,'focus'),selected=pane.getByRole('tab',{name:closing,exact:true});
    await selected.click();await browserExpect(selected).toBeFocused();
    if(action==='Delete')await selected.press('Delete');
    else await pane.getByRole('button',{name:`Close ${closing}`,exact:true}).click();
    await browserExpect(pane.getByRole('tab')).toHaveCount(2);
    const remaining=pane.getByRole('tab',{name:survivor,exact:true});
    await browserExpect(remaining).toHaveAttribute('aria-selected','true');
    await browserExpect(remaining).toBeFocused({timeout:1500});
  }finally{await page.close();}
});

test('returns focus to the unchanged selected tab when an inactive tab is closed',async()=>{
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  try{
    const {pane}=await mount(page,'focus');
    await pane.getByRole('button',{name:'Close Other source',exact:true}).click();
    await browserExpect(pane.getByRole('tab')).toHaveCount(2);
    const selected=pane.getByRole('tab',{name:'Evidence one',exact:true});
    await browserExpect(selected).toHaveAttribute('aria-selected','true');
    await browserExpect(selected).toBeFocused({timeout:1500});
  }finally{await page.close();}
});

test.each(['Delete','close button'])('returns focus to the opener when the final tab is removed with %s',async action=>{
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  try{
    const {pane}=await mount(page,'focus-final');
    if(action==='Delete')await pane.getByRole('tab',{name:'Evidence one',exact:true}).press('Delete');
    else await pane.getByRole('button',{name:'Close Evidence one',exact:true}).click();
    await browserExpect(pane).toHaveCount(0);
    await browserExpect(page.getByRole('button',{name:'Open source',exact:true})).toBeFocused({timeout:1500});
  }finally{await page.close();}
});

test('overlays the whole co-pilot pane body without moving the screen',async()=>{
  // Given the co-pilot pane beside the screen.
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  try {
    const {pane}=await mount(page),screen=await page.locator('main').boundingBox();
    // Then the source pane covers exactly the co-pilot pane, and the screen keeps its bounds.
    expect(await pane.boundingBox()).toEqual(await page.getByRole('region',{name:'Co-pilot conversation'}).boundingBox());
    expect((await pane.boundingBox())?.width).toBe(400);
    await page.reload();await page.getByRole('button',{name:'Open source',exact:true}).click();
    expect(await page.locator('main').boundingBox()).toEqual(screen);
  } finally {await page.close();}
});

test('paints the dark record palette and the cited passage highlight without clipping narrow source content',async()=>{
  // Given the source pane in the dark theme.
  const page=await browser.newPage({viewport:{width:1280,height:900},colorScheme:'dark'});
  try{
    const {pane,body}=await mount(page);
    await browserExpect(pane).toBeVisible();
    // Then it paints the theme background, tags the record, highlights the cited passage and its body never scrolls sideways.
    expect(await pane.evaluate(element=>getComputedStyle(element).backgroundColor)).toBe(await themeColor(page,'--background'));
    const tag=pane.getByText('From the record',{exact:true}),mark=pane.locator('mark');
    expect(await tag.evaluate(element=>getComputedStyle(element).backgroundColor)).toBe(await themeColor(page,'--muted'));
    expect(await mark.evaluate(element=>getComputedStyle(element).backgroundColor)).toBe(await themeColor(page,'--primary'));
    expect(await mark.evaluate(element=>getComputedStyle(element).color)).toBe(await themeColor(page,'--primary-foreground'));
    expect(await mark.evaluate(element=>getComputedStyle(element).backgroundColor)).not.toBe(await pane.evaluate(element=>getComputedStyle(element).backgroundColor));
    expect(await body.evaluate(element=>element.scrollWidth<=element.clientWidth)).toBe(true);
    const directory:unknown=import.meta.env.P5_SOURCE_CAPTURE_DIR;
    if(typeof directory==='string'&&directory){
      await page.screenshot({path:`${directory}/evidence-dark-passage.png`});
      await body.evaluate(element=>{element.scrollTop=0;});
      await page.screenshot({path:`${directory}/evidence-dark-metadata.png`});
    }
  }finally{await page.close();}
});
