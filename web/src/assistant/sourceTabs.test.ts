import {describe,expect,it} from 'vitest';
import {addSourceTab,closeSourceTab,conversationListLoaded,pruneSourceScopes,readSourceTabs,sourceScope,sourceTabKey,writeSourceTabs} from './sourceTabs';
const tab=(index:number)=>({kind:'object' as const,objectId:`o${index}`});
function memoryStorage(keys:readonly string[]){
  const values=new Map(keys.map(key=>[key,'{}']));
  return {values,storage:{get length(){return values.size;},key:(index:number)=>[...values.keys()][index]??null,removeItem:(key:string)=>{values.delete(key);}}};
}
describe('conversation source tabs',()=>{
  it('persists opaque descriptors, not source content or credentials, within the tab cap',()=>{
    let state=readSourceTabs(null);
    for(let i=0;i<130;i++)state=addSourceTab(state,{kind:'reference',runId:`r${i}`,referenceIndex:i});
    const stored=writeSourceTabs(state);
    expect(readSourceTabs(stored)).toEqual(state);
    expect(state.tabs).toHaveLength(12);
    expect(stored).not.toMatch(/quote|token|content|locator/);
  });
  it('deduplicates tabs, selects the existing tab, and picks a neighbour on close',()=>{
    const first={kind:'object' as const,objectId:'a'},second={kind:'object' as const,objectId:'b'};
    const state=addSourceTab(addSourceTab(addSourceTab(readSourceTabs(null),first),second),first);
    expect(state.tabs).toHaveLength(2);expect(state.activeKey).toBe(sourceTabKey(first));
    expect(closeSourceTab(state,sourceTabKey(first)).activeKey).toBe(sourceTabKey(second));
    expect(closeSourceTab(closeSourceTab(state,sourceTabKey(first)),sourceTabKey(second))).toEqual({tabs:[],activeKey:''});
  });
  it('rejects malformed or injected storage and partitions account and conversation',()=>{
    for(const raw of ['{}','{broken',JSON.stringify({tabs:[{kind:'reference',runId:'r',referenceIndex:-1}],activeKey:'r'}),
      JSON.stringify({tabs:[{kind:'object',objectId:'a',token:'secret'}],activeKey:'a'})])expect(readSourceTabs(raw)).toEqual({tabs:[],activeKey:''});
    const scopes=[sourceScope('a','c'),sourceScope('b','c'),sourceScope('a','other')];
    expect(new Set(scopes).size).toBe(3);
    expect(sourceScope('a','c')).toBe('ontograph:source-tabs:v1:["a","c"]');
  });
  it('keeps at most 12 tabs per scope, dropping the first-opened tab first',()=>{
    let state=readSourceTabs(null);
    for(let i=0;i<12;i++)state=addSourceTab(state,tab(i));
    state=addSourceTab(state,tab(0));
    expect(state.tabs).toHaveLength(12);expect(state.activeKey).toBe(sourceTabKey(tab(0)));
    state=addSourceTab(state,tab(12));
    expect(state).toEqual({tabs:Array.from({length:12},(_,i)=>tab(i+1)),activeKey:sourceTabKey(tab(12))});
  });
  it('trims a longer stored scope to 12 tabs without dropping the active tab',()=>{
    const tabs=Array.from({length:15},(_,i)=>tab(i));
    expect(readSourceTabs(JSON.stringify({tabs,activeKey:sourceTabKey(tab(1))}))).toEqual({tabs:[tab(1),...tabs.slice(4)],activeKey:sourceTabKey(tab(1))});
  });
  it('prunes only the stored scopes of conversations missing from the list',()=>{
    // Given scopes of this account's listed and missing conversations, another account's, and keys that only look alike.
    const kept=[sourceScope('a','c1'),sourceScope('b','gone'),'harbor.assistant.source-width.v1','ontograph:source-tabs:v1:{broken',
      `ontograph:source-tabs:v1:${JSON.stringify(['a','gone','extra'])}`,`ontograph:source-tabs:v1:${JSON.stringify(['a','gone'],null,1)}`];
    const {values,storage}=memoryStorage([sourceScope('a','gone'),...kept,sourceScope('a','old')]);
    // When the list holds c1 and c2, then only this account's scopes of missing conversations go.
    pruneSourceScopes(storage,'a',['c1','c2']);
    expect([...values.keys()]).toEqual(kept);
  });
  it('leaves storage alone when it cannot be read or changed',()=>{
    const blocked={get length():number{throw new DOMException('Blocked','SecurityError');},key:()=>null,removeItem:()=>{}};
    expect(()=>pruneSourceScopes(blocked,'a',[])).not.toThrow();
    const {values,storage}=memoryStorage([sourceScope('a','gone')]);
    storage.removeItem=()=>{throw new DOMException('Blocked','SecurityError');};
    expect(()=>pruneSourceScopes(storage,'a',[])).not.toThrow();
    expect(values.size).toBe(1);
  });
  it('prunes only against a conversation list that loaded and holds the selected conversation',()=>{
    const list={conversations:[{id:'c1'}],selectedId:'c1',loading:false,busy:false,error:''};
    expect(conversationListLoaded(list)).toBe(true);
    expect(conversationListLoaded({...list,conversations:[],selectedId:''})).toBe(true);
    for(const unsettled of [{...list,loading:true},{...list,busy:true},{...list,error:'Conversations unavailable'},{...list,selectedId:'c2'},{...list,conversations:[]}])
      expect(conversationListLoaded(unsettled)).toBe(false);
  });
});
