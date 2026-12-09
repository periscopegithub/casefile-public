import {useEffect,useState} from 'react';
import type {StepInput} from '../copilot/uiActions';
import {buttonVariants} from '../ui/button';
import type {AnalyticalReference} from './analyticalContracts';
import type {AnalyticalTrace,TraceScope} from './analyticalTrace';
import {TraceRecord} from './PersonalAITrace';
import {RuntimeToolCard} from './RuntimeToolCard';
import {citationNumbers,citedReferences,evidenceReferences,referencePreview} from './referenceText';
import type {Run} from './runContracts';
import {recordedStep,stepSummary} from './toolCards';
import type {ToolStep} from './toolCardContract';
import {useStepTrace} from './useStepTrace';

export type TraceTarget={readonly scope:TraceScope;readonly sequence:number|null};
type Props={
  readonly scope:TraceScope;readonly run:Run;readonly visible:boolean;
  readonly onOpen:(reference:AnalyticalReference)=>void;readonly onRunStep:(input:StepInput)=>void;
  readonly onInspect?:((target:TraceTarget)=>void)|undefined;
  readonly onTrace?:((trace:AnalyticalTrace|null)=>void)|undefined;
};
const outline=buttonVariants({variant:'outline',size:'sm'});
const steps='mt-3 min-w-0 border-t border-border pt-2 text-sm [&_:is(p,code,pre)]:[overflow-wrap:anywhere]';
const stepRow='mt-2 border-l-2 border-border px-2';
const summary='cursor-pointer py-2 [overflow-wrap:anywhere]';
export function PersonalToolActivity(props:Props) {
  return <PrivateSteps key={JSON.stringify(props.scope)} {...props}/>;
}
function PrivateSteps({scope,run,visible,onOpen,onRunStep,onInspect,onTrace}:Props) {
  const active=run.status==='queued'||run.status==='running';
  const [open,setOpen]=useState(active);
  const [inspected,setInspected]=useState<number|null|undefined>();
  const state=useStepTrace(scope,visible,active);
  useEffect(()=>setOpen(active),[active]);
  const references=run.analytical_result?citedReferences(run.analytical_result):[];
  const numbers=run.analytical_result?citationNumbers(run.analytical_result):undefined;
  const trace=state.trace;
  useEffect(()=>{onTrace?.(trace);},[trace,onTrace]);
  function inspect(sequence:number|null) {
    if(onInspect)onInspect({scope,sequence});else setInspected(sequence);
  }
  return <details className={steps} open={open} onToggle={event=>setOpen(event.currentTarget.open)}>
    <summary className={summary}>{trace?stepSummary(trace.tools,active):'Recorded steps · private to you'}</summary>
    {open&&<div className="flex flex-col items-start gap-2"><p className="text-muted-foreground">Read-only execution metadata for this private turn. No hidden reasoning is stored or shown.</p>
      {state.error&&<p className="text-destructive">{state.error}</p>}
      {!trace&&!state.error&&<p>Loading recorded steps…</p>}
      <button type="button" className={outline} onClick={state.refresh}>Refresh recorded steps</button>
      {trace&&<><button type="button" className={outline} onClick={()=>inspect(null)}>Inspect turn record</button>
        {trace.tools.map(step=><StepRow key={step.sequence} step={step} active={active} references={references} numbers={numbers}
          turnOutcome={!active&&trace.outcome==='interrupted'?'interrupted':run.status}
          onOpen={onOpen} onRunStep={onRunStep} onInspect={()=>inspect(step.sequence)}/>)}
        {inspected!==undefined&&<section aria-label="Recorded trace" className="flex w-full flex-col items-start gap-2"><button type="button" className={outline} onClick={()=>setInspected(undefined)}>Close trace</button>
          <TraceRecord trace={inspected===null?trace:{...trace,tools:trace.tools.filter(step=>step.sequence===inspected)}}/>
        </section>}
      </>}
    </div>}
  </details>;
}
function StepRow({step,active,turnOutcome,references,numbers,onOpen,onRunStep,onInspect}:{readonly step:ToolStep;readonly active:boolean;readonly turnOutcome:AnalyticalTrace['outcome'];readonly references:readonly AnalyticalReference[];
  readonly numbers:ReadonlyMap<number,number>|undefined;readonly onOpen:Props['onOpen'];readonly onRunStep:Props['onRunStep'];readonly onInspect:()=>void}) {
  const [expanded,setExpanded]=useState(active);
  useEffect(()=>setExpanded(active),[active]);
  return <details className={`${stepRow} w-full`} open={expanded} onToggle={event=>setExpanded(event.currentTarget.open)}>
    <summary className={summary}>{step.sequence}. {step.call.tool} · {step.refusal?'Refused':step.outcome==='failed'?'Failed':step.outcome==='started'?(active?'Running':`Not finished (turn ${turnOutcome})`):'Complete'}{step.refusal?` · ${step.refusal}`:''}</summary>
    {expanded&&<div className="flex flex-col items-start gap-2"><p className="text-muted-foreground">Plugin: {step.plugin??'Not recorded'} · {step.tool_version}</p>
      <RuntimeToolCard step={step} {...recordedStep(step,references,numbers)} onOpen={onOpen} onRunStep={onRunStep}/>
      {step.output_sha256&&<details><summary className="cursor-pointer">Output digest</summary><code className="font-mono text-xs [overflow-wrap:anywhere]">{step.output_sha256}</code></details>}
      <button type="button" className={outline} onClick={onInspect}>Inspect step {step.sequence}</button>
    </div>}
  </details>;
}
export function EvidenceToolActivity({run,onOpen,onInspect}:{readonly run:Run;readonly onOpen:Props['onOpen'];readonly onInspect?:((index:number)=>void)|undefined}) {
  const active=run.status==='queued'||run.status==='running';
  const [open,setOpen]=useState(active);
  useEffect(()=>setOpen(active),[active]);
  const references=run.result?evidenceReferences(run.result):[];
  return <details className={steps} open={open} onToggle={event=>setOpen(event.currentTarget.open)}>
    <summary className={summary}>Recorded steps ({run.steps.length})</summary>
    {!run.steps.length&&<p className="text-muted-foreground">No tool calls recorded.</p>}
    {run.steps.map((step,index)=>{
      const hits=references.filter(reference=>step.evidence_ids.includes(reference.evidence_id));
      const uncited=new Set(step.evidence_ids.filter(id=>!hits.some(hit=>hit.evidence_id===id))).size;
      return <details className={stepRow} key={index} open={active}><summary className={summary}>{step.tool} · {step.summary}</summary>
        <div className="flex flex-col items-start gap-2">
          <p className="text-muted-foreground">This step's full results weren't saved; showing the recorded summary and cited sources.</p>
          {uncited>0&&<p>{uncited} uncited references not saved with this answer</p>}
          {hits.map(reference=><div className="assistant-record w-full" key={reference.id}><span className="assistant-record-tag">From the record</span>
            <p>{reference.locator}</p><pre className="property-value">{referencePreview(reference).value}</pre>
            <button type="button" className={outline} onClick={()=>onOpen(reference)}>Open source [{references.indexOf(reference)+1}]</button></div>)}
          {onInspect&&<button type="button" className={outline} onClick={()=>onInspect(index)}>Inspect step {index+1}</button>}
        </div>
      </details>;
    })}
  </details>;
}
