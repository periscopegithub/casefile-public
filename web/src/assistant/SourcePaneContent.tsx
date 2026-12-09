import {HTTPError} from 'ky';
import {useEffect,useRef,useState} from 'react';
import {Link} from 'react-router';
import {errorMessage} from '../api/client';
import {useApi} from '../api/session';
import {usePresentation} from '../api/usePresentation';
import {filenameFrom,saveBlob} from '../dashboard/download';
import {useDataRequest} from '../data/useDataRequest';
import {entityDetailSchema,type EntityDetail} from '../entities/detail/detailContracts';
import {formatValue} from '../entities/entityFormat';
import {href} from '../router/routes';
import {downloadName,sourceDetailSchema,type SourceDetail} from '../sources/sourcesContracts';
import {buttonVariants} from '../ui/button';
import {ReferenceRecord} from './ReferenceRecord';
import {TraceRecord} from './PersonalAITrace';
import {useStepTrace} from './useStepTrace';
import type {TraceTarget} from './ToolActivity';
import type {SourcePaneProps} from './SourcePane';
import {EvidenceStepRecord} from './EvidenceStepRecord';

const outline=buttonVariants({variant:'outline',size:'sm'});
const statusText='text-muted-foreground';
type Props=Pick<SourcePaneProps,'content'|'conversationId'|'onRunStep'|'onSummary'|'onReference'>;
export function SourcePaneContent({content,conversationId,onSummary,onRunStep,onReference}:Props) {
  switch(content.kind) {
    case 'evidence-step':return <EvidenceStepRecord step={content.step} references={content.references} onOpen={onReference}/>;
    case 'reference': {
      const reference=content.reference;
      const record=<ReferenceRecord reference={reference}/>;
      switch(reference.kind){
        case 'evidence':return <CitedSource key={reference.evidence_id} evidenceId={reference.evidence_id} quote={reference.quote} locator={reference.locator}/>;
        case 'summary':return <div className="flex flex-col items-start gap-2"><h3 className="text-base font-semibold">Calculated summary</h3>{record}
          <button type="button" className={outline} onClick={()=>onSummary(reference.summary_id,reference.run_id)}>Open in Summaries</button></div>;
        case 'comparison':return <div className="flex flex-col items-start gap-2"><h3 className="text-base font-semibold">Calculated comparison</h3>{record}<div className="flex flex-wrap gap-2">
          <button type="button" className={outline} onClick={()=>onSummary(reference.summary_id,reference.earlier_run_id)}>Open in Summaries · earlier run</button>
          <button type="button" className={outline} onClick={()=>onSummary(reference.summary_id,reference.later_run_id)}>Open in Summaries · later run</button>
        </div></div>;
        case 'source':return record;
        default:{const exhaustive:never=reference;return exhaustive;}
      }
    }
    case 'trace':return conversationId===undefined||content.target.scope.conversationId===conversationId
      ? <RecordedTrace key={JSON.stringify(content.target)} target={content.target}/>
      : <p role="status" className={statusText}>This trace is unavailable for this account.</p>;
    case 'object':return <CurrentObject key={content.objectId} objectId={content.objectId} onRunStep={onRunStep}/>;
    case 'unavailable':return <p role="status" className={statusText}>Source unavailable. It may no longer be accessible in this conversation.</p>;
    default: {const exhaustive:never=content;return exhaustive;}
  }
}

function RecordedTrace({target}:{readonly target:TraceTarget}) {
  const state=useStepTrace(target.scope,true,false),trace=state.trace;
  const tools=trace?.tools.filter(tool=>target.sequence===null||tool.sequence===target.sequence);
  return <section aria-label="Private recorded trace" className="flex flex-col items-start gap-2">
    <p>Read-only execution metadata for this private turn. No hidden reasoning is stored or shown.</p>
    <p>Usage belongs to the whole turn, not an individual tool call.</p>
    <button type="button" className={outline} onClick={state.refresh}>Refresh trace</button>
    {state.error&&<p className="text-destructive" role="alert">{state.error}</p>}
    {!trace&&!state.error&&<p role="status" className={statusText}>Loading recorded trace…</p>}
    {trace&&tools&&(target.sequence!==null&&!tools.length
      ? <p role="status" className={statusText}>The selected recorded step is unavailable.</p>
      : <TraceRecord trace={{...trace,tools}}/>)}
  </section>;
}

type Read<T>={readonly value:T|null;readonly missing:boolean;readonly error:string};
// The path and revision decide what is read; the parser only checks the answer to that path.
function useRead<T>(path:string,parse:(raw:unknown)=>T,revision:number):Read<T> {
  const api=useApi();
  const [state,setState]=useState<Read<T>>({value:null,missing:false,error:''});
  useEffect(()=>{
    const controller=new AbortController();setState({value:null,missing:false,error:''});
    void api.get(path,{signal:controller.signal}).json()
      .then(raw=>{const value=parse(raw);if(!controller.signal.aborted)setState({value,missing:false,error:''});})
      .catch(async(cause:unknown)=>{
        if(controller.signal.aborted)return;
        const missing=cause instanceof HTTPError&&cause.response.status===404;
        const message=missing?'':await errorMessage(cause);
        if(!controller.signal.aborted)setState({value:null,missing,error:message});
      });
    return()=>controller.abort();
  },[api,path,revision]);
  return state;
}

function parseObject(objectId:string){
  return (raw:unknown):EntityDetail=>{
    const detail=entityDetailSchema.parse(raw);
    if(detail.object.id!==objectId)throw new TypeError('Object response does not match this source tab.');
    return detail;
  };
}

function CurrentObject({objectId,onRunStep}:{readonly objectId:string;readonly onRunStep:SourcePaneProps['onRunStep']}) {
  const [revision,setRevision]=useState(0);
  const {presentation}=usePresentation();
  const {value:detail,missing,error}=useRead(`objects/${encodeURIComponent(objectId)}`,parseObject(objectId),revision);
  if(missing)return <p role="status" className={statusText}>This entity is unavailable.</p>;
  if(error)return <p className="text-destructive" role="alert">{error} <button type="button" className={outline} onClick={()=>setRevision(value=>value+1)}>Retry entity</button></p>;
  if(!detail)return <p role="status" className={statusText}>Loading current entity…</p>;
  const {object,definition}=detail;
  const typeLabel=presentation?.object_types[object.type_id]?.label??definition.label;
  const rows=definition.properties.filter(property=>!property.deprecated).flatMap(property=>{
    const text=Object.hasOwn(object.properties,property.name)?formatValue(object.properties[property.name]):'';
    const sourceId=Object.hasOwn(object.property_sources,property.name)?object.property_sources[property.name]??'':'';
    const source=sourceId&&Object.hasOwn(detail.source_labels,sourceId)?detail.source_labels[sourceId]??'':'';
    return text?[{name:property.name,label:property.label,text,source}]:[];
  });
  return <section aria-label="Current entity" className="flex flex-col items-start gap-2">
    <p className={statusText}>Current view, not a historical snapshot of the tool result.</p>
    <h3 className="text-base font-semibold">{object.name}</h3><p>{typeLabel}</p>
    {object.description&&<p>{object.description}</p>}
    {rows.length>0&&<dl className="grid w-full grid-cols-[minmax(0,1fr)_minmax(0,2fr)] gap-x-3 gap-y-1">{rows.map(row=><div key={row.name} className="contents">
      <dt className="text-muted-foreground">{row.label}</dt>
      <dd className="m-0">{row.text}{row.source&&<span className="text-muted-foreground"> · {row.source}</span>}</dd>
    </div>)}</dl>}
    <div className="flex flex-wrap gap-2">
      <button type="button" className={outline} onClick={()=>onRunStep({label:'Show in graph',action:'open_graph',params:{object_ids:[object.id]}})}>Show in graph</button>
      <Link className={outline} to={href('entity',{typeId:object.type_id,objectId:object.id})}>Open entity</Link>
    </div>
  </section>;
}

function CitedSource({evidenceId,quote,locator}:{readonly evidenceId:string;readonly quote:string;readonly locator:string}) {
  const {value,missing,error}=useRead(`sources/${encodeURIComponent(evidenceId)}`,raw=>sourceDetailSchema.parse(raw),0);
  if(missing)return <p role="status" className={statusText}>This source is unavailable</p>;
  if(error)return <p className="text-destructive" role="alert">{error}</p>;
  if(!value)return <p role="status" className={statusText}>Loading source…</p>;
  return <EvidenceRecord document={value} quote={quote} locator={locator}/>;
}

// Counts overlapping matches too, so 'aba' in 'ababa' is two candidate passages.
function occurrences(content:string,quote:string):number {
  let count=0;
  if(!quote)return count;
  for(let at=content.indexOf(quote);at>=0;at=content.indexOf(quote,at+1))count++;
  return count;
}

export function EvidenceRecord({document,quote,locator}:{readonly document:SourceDetail;readonly quote:string;readonly locator:string}) {
  const highlight=useRef<HTMLElement>(null);
  const downloads=useDataRequest();
  const first=quote?document.content.indexOf(quote):-1;
  const times=occurrences(document.content,quote);
  const offset=times===1?first:-1;
  useEffect(()=>{highlight.current?.scrollIntoView({block:'center'});},[document.content,quote]);
  return <section className="flex flex-col items-start gap-2">
    <span className="rounded-sm bg-muted px-1.5 py-0.5 text-xs font-medium text-muted-foreground">From the record</span>
    <h3 className="text-base font-semibold">{document.title}</h3>
    <p>{document.source_label}</p>
    <p className={statusText}>This source is shown as it is now, not as a preserved snapshot of the cited turn. The date, version and digest below describe it now.</p>
    <p>{document.occurred_at} · version {document.version} · normalized text {document.locator}</p>
    <p>Cited location: {locator}</p>
    {document.sha256&&<p>Normalized text SHA-256: <code className="font-mono text-xs">{document.sha256}</code></p>}
    {offset<0&&<><p role="status">{times>1?`This passage appears ${times} times in the source, so it isn't highlighted.`
      :'The cited passage was not found exactly in the supplied text. No substitute is highlighted.'}</p><pre className="property-value">{quote}</pre></>}
    {downloads.error&&<p className="text-destructive" role="alert">{downloads.error}</p>}
    <button type="button" className={outline} disabled={downloads.busy} onClick={()=>void downloads.run(async client=>{
      const file=await client.download(`evidence/${encodeURIComponent(document.id)}/download`);
      if(file)saveBlob(file.blob,filenameFrom(file.disposition,downloadName(document)));
    })}>Download original {document.kind}</button>
    <p className={statusText}>Original format: {document.kind}. Source locations refer to the normalized text shown below.</p>
    <pre className="w-full font-sans whitespace-pre-wrap [overflow-wrap:anywhere]">{offset<0?document.content:<>{document.content.slice(0,offset)}<mark ref={highlight} className="rounded-sm bg-primary text-primary-foreground">{quote}</mark>{document.content.slice(offset+quote.length)}</>}</pre>
  </section>;
}
