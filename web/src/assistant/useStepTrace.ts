import {useEffect, useRef, useState} from 'react';
import {errorMessage} from '../api/client';
import {useApi, useSession} from '../api/session';
import {loadAnalyticalTrace, type AnalyticalTrace, type TraceScope} from './analyticalTrace';

export function useStepTrace(scope: TraceScope, enabled: boolean, active: boolean) {
  const api=useApi();
  const {token}=useSession();
  const [state,setState]=useState<{readonly key:string;readonly trace:AnalyticalTrace|null;readonly error:string}|null>(null);
  const [refresh,setRefresh]=useState(0);
  const completedRead=useRef<{readonly key:string;readonly refresh:number}|null>(null);
  const key=JSON.stringify([token,scope.conversationId,scope.turnId,scope.runId]);
  const [foreground,setForeground]=useState(()=>typeof document==='undefined'||!document.hidden);
  useEffect(()=>{
    completedRead.current=null;
    setState(null);
  },[key]);
  useEffect(()=>{
    const change=()=>setForeground(!document.hidden);
    document.addEventListener('visibilitychange',change);
    return ()=>document.removeEventListener('visibilitychange',change);
  },[]);
  useEffect(()=>{
    if(active)completedRead.current=null;
    if (!enabled || !foreground) return;
    if(!active&&completedRead.current?.key===key&&completedRead.current.refresh===refresh)return;
    const controller=new AbortController();
    let timer:ReturnType<typeof setTimeout>|undefined;
    async function read() {
      try {
        const result=await loadAnalyticalTrace(api,scope,controller.signal);
        if (!controller.signal.aborted) {
          setState({key,trace:result,error:''});
          if(!active)completedRead.current={key,refresh};
        }
      } catch(cause:unknown) {
        const error=await errorMessage(cause);
        if (!controller.signal.aborted) {
          setState(previous=>({key,trace:previous?.key===key?previous.trace:null,error}));
          if(!active&&completedRead.current?.key===key)completedRead.current={key,refresh};
        }
      }
      if (active&&!controller.signal.aborted) timer=setTimeout(()=>void read(),3000);
    }
    void read();
    return ()=>{controller.abort();clearTimeout(timer);};
  },[api,scope.conversationId,scope.turnId,scope.runId,key,enabled,active,foreground,refresh]);
  return {trace:state?.key===key?state.trace:null,error:state?.key===key?state.error:'',refresh:()=>setRefresh(value=>value+1)};
}
