import {buttonVariants} from '../ui/button';
import type {AnalyticalReference} from './analyticalContracts';
import {referencePreview} from './referenceText';
import type {Run} from './runContracts';

export function EvidenceStepRecord({step,references,onOpen}:{
  readonly step:Run['steps'][number];readonly references:readonly AnalyticalReference[];
  readonly onOpen:((reference:AnalyticalReference)=>void)|undefined;
}) {
  const hits=references.filter(reference=>reference.kind==='evidence').filter(reference=>step.evidence_ids.includes(reference.evidence_id));
  const cited=new Set(hits.map(reference=>reference.evidence_id));
  const uncited=new Set(step.evidence_ids.filter(id=>!cited.has(id))).size;
  return <section aria-label="Recorded evidence-search step" className="flex flex-col gap-2 text-sm"><h3 className="text-base font-semibold">Recorded evidence-search step</h3>
    <p>Read-only metadata from this conversation's saved run. No hidden reasoning is stored or shown.</p>
    <h4 className="font-medium">{step.tool}</h4><p>{step.summary}</p>
    <p>This step's full results and detailed trace weren't saved; showing the recorded summary and cited sources.</p>
    <p>{cited.size} cited sources{uncited>0?` · ${uncited} uncited reference${uncited===1?'':'s'} not saved with this answer`:''}</p>
    {hits.length>0&&<section aria-label="Cited sources" className="flex flex-col gap-2">{hits.map(reference=><div key={reference.id} className="assistant-record">
      <span className="assistant-record-tag">From the record</span><p>{reference.locator}</p>
      <pre className="property-value">{referencePreview(reference).value}</pre>
      {onOpen&&<button type="button" className={`${buttonVariants({variant:'outline',size:'sm'})} self-start`} onClick={()=>onOpen(reference)}>Open source [{references.indexOf(reference)+1}]</button>}
    </div>)}</section>}
    <details><summary className="cursor-pointer">Recorded summary fields</summary><pre className="property-value">{JSON.stringify({tool:step.tool,summary:step.summary,evidence_count:new Set(step.evidence_ids).size},null,2)}</pre></details>
  </section>;
}
