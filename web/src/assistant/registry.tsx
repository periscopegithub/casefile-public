import {createContext,useContext,type ComponentType} from 'react';
import {X} from 'lucide-react';
import type {AnswerOrigin,ProposalDraft} from '../proposals/proposalDraft';
import type {AnalyticalReference} from './analyticalContracts';
import {AnalyticalAnswer} from './AnalyticalAnswer';
import type {ChatTurn} from './chatContracts';
import {EvidenceAnswer} from './EvidenceAnswer';
import type {Explainer} from './NoEvidenceExplainer';
import type {Run} from './runContracts';
export {reference,referenceRenderer} from './referenceRenderers';
export {stepRegistry as step} from './toolCards';
export {command} from './commands';

type AnswerTurn=Partial<Pick<ChatTurn,'id'|'sequence'>>;
export type AnswerProps={readonly run:Run;readonly turn?:AnswerTurn|undefined;readonly historyOnly:boolean;readonly canDraft:boolean;
  readonly onReference:(reference:AnalyticalReference)=>void;readonly onPropose:(draft:ProposalDraft)=>void;readonly explainer?:Explainer|undefined};
// The conversation whose turns are rendered: a draft from a turn's answer names both, never anything the user typed.
export const AnswerConversation=createContext('');
export function useDraftOrigin(turn:AnswerTurn|undefined):AnswerOrigin|undefined{
  const conversation=useContext(AnswerConversation);
  return conversation&&turn?.id&&turn.sequence!==undefined?{kind:'assistant',conversation_id:conversation,turn_id:turn.id,sequence:turn.sequence}:undefined;
}
function EvidenceRenderer({run,turn,...props}:AnswerProps){
  const origin=useDraftOrigin(turn);
  return run.result?<EvidenceAnswer {...props} mode={run.mode} result={run.result} completed={run.status==='completed'} origin={origin}/>:null;
}
function AnalyticalRenderer({run,turn,...props}:AnswerProps){
  const origin=useDraftOrigin(turn);
  return <>{run.analytical_result&&<AnalyticalAnswer {...props} result={run.analytical_result} origin={origin}/>}<EvidenceRenderer {...props} run={run} turn={turn}/></>;
}
function UnknownAnswer({run}:AnswerProps){return <><p>Answer renderer unavailable. Inspect the recorded run before interpreting it.</p><code>{run.id}</code></>;}
export const answer:ReadonlyMap<string,ComponentType<AnswerProps>>=new Map([
  ['evidence_search',EvidenceRenderer],['live',EvidenceRenderer],['personal',AnalyticalRenderer],
]);
export function answerRenderer(mode:string):ComponentType<AnswerProps>{return answer.get(mode)??UnknownAnswer;}

export type ContextProps={readonly objects:readonly {readonly id:string;readonly name:string}[];readonly disabled:boolean;
  readonly onRemoveObject:(id:string)=>void};
function ObjectsContext({objects,disabled,onRemoveObject}:ContextProps){return <>{objects.map(object=><span key={object.id}
  className="assistant-context-chip inline-flex items-center gap-1 rounded-md border border-border bg-card px-2 py-0.5 text-xs">{object.name}
  <button type="button" disabled={disabled} aria-label={`Remove context: ${object.name}`} onClick={()=>onRemoveObject(object.id)}
    className="rounded text-muted-foreground hover:text-foreground disabled:opacity-50"><X size={14} aria-hidden="true"/></button></span>)}</>;}
function UnknownContext(){return <span className="notice text-xs text-muted-foreground">Context renderer unavailable. No context was attached automatically.</span>;}
// Selected objects are supplied by assistant-core, not a separately installed plugin.
export const context:ReadonlyMap<string,ComponentType<ContextProps>>=new Map([
  ['harbor/assistant-core',ObjectsContext],
]);
export function contextRenderer(plugin:string):ComponentType<ContextProps>{return context.get(plugin)??UnknownContext;}
