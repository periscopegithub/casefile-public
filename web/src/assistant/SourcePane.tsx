import {useEffect,useId,useLayoutEffect,useRef} from 'react';
import {X} from 'lucide-react';
import type {StepInput} from '../copilot/uiActions';
import {buttonVariants} from '../ui/button';
import type {AnalyticalReference} from './analyticalContracts';
import {useAssistantLayer} from './AssistantLayers';
import {separationNotice} from './referenceText';
import type {Run} from './runContracts';
import {SourcePaneContent} from './SourcePaneContent';
import type {TraceTarget} from './ToolActivity';

export type SourceTab = {readonly key:string;readonly label:string};
export type SourceContent =
  | {readonly kind:'reference';readonly reference:AnalyticalReference}
  | {readonly kind:'trace';readonly target:TraceTarget}
  | {readonly kind:'evidence-step';readonly step:Run['steps'][number];readonly references:readonly AnalyticalReference[]}
  | {readonly kind:'object';readonly objectId:string}
  | {readonly kind:'unavailable'};
export type SourcePaneProps = {
  readonly tabs:readonly SourceTab[];readonly activeKey:string;readonly content:SourceContent;readonly visible:boolean;
  readonly onSelect:(key:string)=>void;readonly onCloseTab:(key:string)=>void;readonly onHide:()=>void;
  readonly onRunStep:(input:StepInput)=>void;readonly onSummary:(summaryId:string,runId:string)=>void;
  readonly onReference?:((reference:AnalyticalReference)=>void)|undefined;
  /** The open conversation; a trace tab of another conversation is shown as unavailable. */
  readonly conversationId?:string|undefined;
};

export function SourcePane(props:SourcePaneProps) {
  const id=useId();
  const pane=useRef<HTMLElement>(null);
  const tabs=useRef<HTMLDivElement>(null);
  const closingTab=useRef<string|null>(null);
  useLayoutEffect(()=>{
    if(!props.visible){closingTab.current=null;return;}
    if(closingTab.current===null||props.tabs.some(tab=>tab.key===closingTab.current))return;
    closingTab.current=null;
    tabs.current?.querySelector<HTMLButtonElement>('[role="tab"][aria-selected="true"]')?.focus();
  },[props.tabs,props.activeKey,props.visible]);
  function closeTab(key:string){closingTab.current=key;props.onCloseTab(key);}
  useAssistantLayer('source',props.visible?props.onHide:undefined);
  useEffect(()=>{
    if(!props.visible)return;
    const origin=document.activeElement;pane.current?.focus({preventScroll:true});
    return()=>{if(origin instanceof HTMLElement&&origin.isConnected)origin.focus({preventScroll:true});};
  },[props.visible]);
  useLayoutEffect(()=>{
    if(props.visible)tabs.current?.querySelector<HTMLButtonElement>('[role="tab"][aria-selected="true"]')?.closest('[data-source-tab]')?.scrollIntoView({block:'nearest',inline:'nearest'});
  },[props.activeKey,props.visible]);
  if(!props.visible)return null;
  return <aside ref={pane} tabIndex={-1} id={id} aria-label="Source pane"
    className="absolute inset-0 z-20 flex min-w-0 flex-col bg-background text-foreground outline-none">
    <header className="flex flex-none items-center justify-between gap-2 border-b border-border px-4 py-3">
      <h3 className="text-base font-semibold">Sources</h3>
      <button type="button" className={buttonVariants({variant:'outline',size:'sm'})} onClick={props.onHide}>Hide sources</button>
    </header>
    <div ref={tabs} role="tablist" aria-label="Open sources" className="flex flex-none overflow-x-auto border-b border-border px-2">
      {props.tabs.map((tab,index)=><div data-source-tab="" className="flex flex-none items-center gap-1" key={tab.key}>
        <button type="button" role="tab" id={`${id}-tab-${index}`} aria-controls={`${id}-content`} aria-selected={tab.key===props.activeKey}
          tabIndex={tab.key===props.activeKey?0:-1} title={tab.label} onClick={()=>props.onSelect(tab.key)}
          className="block max-w-60 truncate px-2 py-2 text-sm text-muted-foreground aria-selected:font-semibold aria-selected:text-foreground aria-selected:shadow-[inset_0_-2px_var(--color-primary)]"
          onKeyDown={event=>{
            let next:number;
            switch(event.key){
              case 'ArrowRight':next=(index+1)%props.tabs.length;break;
              case 'ArrowLeft':next=(index+props.tabs.length-1)%props.tabs.length;break;
              case 'Home':next=0;break;case 'End':next=props.tabs.length-1;break;
              case 'Delete':closeTab(tab.key);event.preventDefault();return;
              default:return;
            }
            const selected=props.tabs[next];if(!selected)return;
            event.preventDefault();props.onSelect(selected.key);
            tabs.current?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
          }}>{tab.label}</button>
        <button type="button" className={buttonVariants({variant:'ghost',size:'icon-xs'})} aria-label={`Close ${tab.label}`} onClick={()=>closeTab(tab.key)}>
          <X aria-hidden="true"/></button>
      </div>)}
    </div>
    <div className="min-h-0 flex-1 overflow-auto p-4 text-sm [overflow-wrap:anywhere]" role="tabpanel" id={`${id}-content`}
      aria-labelledby={`${id}-tab-${props.tabs.findIndex(tab=>tab.key===props.activeKey)}`}>
      <p className="mb-3 text-muted-foreground">{separationNotice}</p>
      <SourcePaneContent key={JSON.stringify([props.activeKey,props.content.kind])} content={props.content} conversationId={props.conversationId}
        onRunStep={props.onRunStep} onSummary={props.onSummary} onReference={props.onReference}/>
    </div>
  </aside>;
}
