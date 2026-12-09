import {useEffect,useState} from 'react';
import {z} from 'zod';

const descriptor=z.discriminatedUnion('kind',[
  z.strictObject({kind:z.literal('reference'),runId:z.string().min(1),referenceIndex:z.number().int().nonnegative()}),
  z.strictObject({kind:z.literal('trace'),runId:z.string().min(1),turnId:z.string().min(1),sequence:z.number().int().nonnegative().nullable()}),
  z.strictObject({kind:z.literal('evidence-step'),runId:z.string().min(1),index:z.number().int().nonnegative()}),
  z.strictObject({kind:z.literal('object'),objectId:z.string().min(1)}),
]);
export type SourceDescriptor=z.infer<typeof descriptor>;
const stored=z.strictObject({tabs:z.array(descriptor),activeKey:z.string()});
export type SourceTabs=z.infer<typeof stored>;
const maxTabs=12,scopePrefix='ontograph:source-tabs:v1:',scopeParts=z.tuple([z.string(),z.string()]);
export function sourceTabKey(tab:SourceDescriptor):string{return JSON.stringify(tab);}
export function sourceScope(staffId:string,conversationId:string):string{
  return `${scopePrefix}${JSON.stringify([staffId,conversationId])}`;
}
function capped(state:SourceTabs):SourceTabs{
  const tabs=[...state.tabs];
  while(tabs.length>maxTabs)tabs.splice(tabs.findIndex(tab=>sourceTabKey(tab)!==state.activeKey),1);
  return {tabs,activeKey:state.activeKey};
}
export function readSourceTabs(raw:string|null):SourceTabs{
  try{
    const parsed=stored.safeParse(raw?JSON.parse(raw):null);
    if(!parsed.success)return {tabs:[],activeKey:''};
    const tabs=[...new Map(parsed.data.tabs.map(tab=>[sourceTabKey(tab),tab])).values()];
    return capped({tabs,activeKey:tabs.some(tab=>sourceTabKey(tab)===parsed.data.activeKey)?parsed.data.activeKey:tabs[0]?sourceTabKey(tabs[0]):''});
  }catch{return {tabs:[],activeKey:''};}
}
export function writeSourceTabs(state:SourceTabs):string{return JSON.stringify(state);}
export function addSourceTab(state:SourceTabs,tab:SourceDescriptor):SourceTabs{
  const key=sourceTabKey(tab);
  return capped({tabs:state.tabs.some(item=>sourceTabKey(item)===key)?state.tabs:[...state.tabs,tab],activeKey:key});
}
export function closeSourceTab(state:SourceTabs,key:string):SourceTabs{
  const index=state.tabs.findIndex(tab=>sourceTabKey(tab)===key),tabs=state.tabs.filter(tab=>sourceTabKey(tab)!==key);
  const neighbour=tabs[Math.min(index,tabs.length-1)];
  return {tabs,activeKey:state.activeKey===key?(neighbour?sourceTabKey(neighbour):''):state.activeKey};
}
// Only keys this module wrote for this account are read; anything that merely looks alike stays.
function conversationOf(key:string,staffId:string):string{
  try{
    const parts=key.startsWith(scopePrefix)?scopeParts.safeParse(JSON.parse(key.slice(scopePrefix.length))):null;
    if(!parts?.success||key!==sourceScope(...parts.data))return '';
    const [staff,conversationId]=parts.data;
    return staff===staffId?conversationId:'';
  }catch{return '';}
}
export function pruneSourceScopes(storage:Pick<Storage,'length'|'key'|'removeItem'>,staffId:string,conversationIds:readonly string[]):void{
  try{
    for(const key of Array.from({length:storage.length},(_,index)=>storage.key(index)??'')){
      const id=conversationOf(key,staffId);
      if(id&&!conversationIds.includes(id))storage.removeItem(key);
    }
  }catch{/* Storage is optional; stale tabs stay until the next load. */}
}
type ConversationList={readonly conversations:readonly {readonly id:string}[];readonly selectedId:string;
  readonly loading:boolean;readonly busy:boolean;readonly error:string};
export function conversationListLoaded(list:ConversationList):boolean{
  return !list.loading&&!list.busy&&!list.error&&(!list.selectedId||list.conversations.some(row=>row.id===list.selectedId));
}
export function usePrunedSourceScopes(staffId:string,list:ConversationList){
  const {conversations}=list,loaded=conversationListLoaded(list);
  useEffect(()=>{
    if(!loaded)return;
    try{pruneSourceScopes(sessionStorage,staffId,conversations.map(row=>row.id));}catch{/* Blocked storage only skips pruning. */}
  },[staffId,conversations,loaded]);
}
function load(scope:string):SourceTabs{
  try{return readSourceTabs(sessionStorage.getItem(scope));}catch{return readSourceTabs(null);}
}
export function useSourceTabs(scope:string){
  const [saved,setSaved]=useState(()=>({scope,state:load(scope)}));
  const [shown,setShown]=useState<string|null>(null);
  const [storageError,setStorageError]=useState('');
  const state=saved.scope===scope?saved.state:load(scope);
  useEffect(()=>{setSaved({scope,state:load(scope)});setStorageError('');},[scope]);
  function update(next:SourceTabs){
    setSaved({scope,state:next});
    try{sessionStorage.setItem(scope,writeSourceTabs(next));setStorageError('');}
    catch{setStorageError('Source tabs are available for this session but could not be saved in this browser.');}
  }
  return {...state,storageError,open:shown===scope&&state.tabs.length>0,
    show:()=>setShown(scope),hide:()=>setShown(null),
    add:(tab:SourceDescriptor)=>{update(addSourceTab(state,tab));setShown(scope);},
    select:(key:string)=>{if(state.tabs.some(tab=>sourceTabKey(tab)===key)){update({...state,activeKey:key});setShown(scope);}},
    close:(key:string)=>update(closeSourceTab(state,key))};
}
