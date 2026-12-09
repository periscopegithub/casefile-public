import {expect as browserExpect} from '@playwright/test';
import {beforeAll,expect,it} from 'vitest';
import {conversation,copilotBundle,openCoPilot} from '../copilot/copilotTestSupport';
import {signIn,tokens} from '../shell/shellTestSupport';
import type {Bundle} from '../test/browserBuild';
import {sourceScope,sourceTabKey,writeSourceTabs} from './sourceTabs';

let code:Bundle;
beforeAll(async()=>{code=await copilotBundle();},120000);

it('drops remembered tabs of conversations that no longer exist once the conversation list loads',async()=>{
  // Given cara's remembered source tabs for a listed and an unlisted conversation, plus keys that only look alike.
  const kept=[sourceScope('cara','c1'),sourceScope('ana','gone'),'ontograph:source-tabs:v1:not-a-scope','ontograph.pane.width'];
  const removed=sourceScope('cara','gone');
  const object={kind:'object' as const,objectId:'o1'},tabs=writeSourceTabs({tabs:[object],activeKey:sourceTabKey(object)});
  const {browser,page,errors,pane,backend}=await openCoPilot(code,'cara','/',{
    conversations:[{conversation:conversation('c1','Kept conversation','2026-11-25T09:00:00Z'),turns:[],last_sequence:0}]});
  try{
    await page.evaluate(({keys,value})=>{for(const key of keys)sessionStorage.setItem(key,value);},{keys:[...kept,removed],value:tabs});
    // When the app loads again and the pane reads the conversation list.
    const reads=backend.detailReads.length;
    await page.reload();await signIn(page,tokens.cara);
    await browserExpect(pane).toBeVisible();
    await browserExpect.poll(()=>backend.detailReads.slice(reads).some(read=>read.id==='c1')).toBe(true);
    // Then the kept conversation still offers its tab, and only cara's tabs of the unlisted conversation are gone.
    await browserExpect(pane.getByRole('button',{name:'Open source tabs',exact:true})).toHaveText('Sources (1)');
    await browserExpect.poll(()=>page.evaluate(()=>Object.keys(sessionStorage).sort())).toEqual([...kept].sort());
    expect(errors).toEqual([]);
  }finally{await browser.close();}
},60000);
