import {describe, expect, it} from 'vitest';
import {renderToStaticMarkup} from 'react-dom/server';
import {analyticalTrace} from './analyticalTestFixtures';
import {analyticalTraceSchema} from './analyticalTrace';
import type {AnalyticalReference} from './analyticalContracts';
import {recordedStep, stepSummary, cardRequest, parseCardModule,stepRegistry,readableInput,cardGraphView} from './toolCards';
import {GenericToolCard} from './GenericToolCard';

const reference: AnalyticalReference = {kind:'evidence',id:'cited',evidence_id:'source',quote:'Exact record text',locator:'Page 2'};
const base = analyticalTrace.tools[0];
if (!base) throw new Error('Missing fixture');
const step = {...base, plugin:'harbor/tool-search-evidence', tool_version:'analytical-tools-v8',
  call:{...base.call,query:'balance',offset:0},reference_ids:['missing','cited','missing']};
// Calls as stored before the graph-tool fields existed; the inspect_object one predates object_set too.
const storedCall={query:'',object_id:'',summary_id:'',run_id:'',other_run_id:'',group_index:0,measure:'',offset:0};
const oldQuery={...storedCall,tool:'query_objects',offset:25,object_set:'{"kind":"base","types":["person"]}'};
const oldInspect={...storedCall,tool:'inspect_object',object_id:'person-1'};
const parsedCall=(call: Record<string,unknown>)=>{
  const parsed=analyticalTraceSchema.parse({...analyticalTrace,tools:[{...base,call}]}).tools[0];
  if (!parsed) throw new Error('Missing step');
  return parsed.call;
};

describe('recorded tool cards',()=>{
  it('counts started calls as unfinished only after their turn stops running',()=>{
    const started={...step,outcome:'started' as const,refusal:null};
    expect(stepSummary([started,started],false)).toBe('Searched evidence 2× · 2 not finished');
    expect(stepSummary([started],true)).toBe('Searched evidence 1×');
  });
  it('resolves only this answer references and counts distinct uncited IDs',()=>{
    const recorded = recordedStep(step,[{...reference,id:'other'},reference]);
    expect(recorded.references).toEqual([{number:2,reference}]);
    expect(recorded.unresolvedCount).toBe(1);
    expect(recordedStep(step,[]).references).toEqual([]);
  });
  it('labels cited references with the answer citation numbers, in number order',()=>{
    const later={...reference,id:'later'};
    const recorded=recordedStep({...step,reference_ids:['cited','later']},[later,reference],new Map([[1,1],[0,2]]));
    expect(recorded.references).toEqual([{number:1,reference},{number:2,reference:later}]);
  });
  it('hides zero default call fields and never fabricates results',()=>{
    const html=renderToStaticMarkup(<GenericToolCard {...recordedStep(step,[reference])} onOpen={()=>{}} onGraph={()=>{}} />);
    expect(html).not.toContain('&quot;offset&quot;'); expect(html).not.toContain('&quot;group_index&quot;');
    expect(html).not.toContain('&quot;object_id&quot;');
    expect(html).toContain('Exact record text'); expect(html).toContain('Page 2'); expect(html).toContain('From the record');
    expect(html).not.toContain('Open missing'); expect(html).toContain('1 uncited reference');
    expect(html.match(/full results weren/g)).toHaveLength(1);
  });
  it('retains nondefault group and offset inputs',()=>{
    const recorded=recordedStep({...step,call:{...step.call,group_index:4,offset:25}},[]);
    const html=renderToStaticMarkup(<GenericToolCard {...recorded} onOpen={()=>{}} onGraph={()=>{}}/>);
    expect(html).toContain('&quot;group_index&quot;: 4');expect(html).toContain('&quot;offset&quot;: 25');
  });
  it('keeps the required group 0 for contributions',()=>{
    const recorded=recordedStep({...step,plugin:'harbor/tool-contributions',call:{...step.call,tool:'contributions',group_index:0}},[]);
    const html=renderToStaticMarkup(<GenericToolCard {...recorded} onOpen={()=>{}} onGraph={()=>{}}/>);
    expect(html).toContain('&quot;group_index&quot;: 0');expect(html).not.toContain('&quot;offset&quot;');
  });
  it.each(['started','failed','completed'] as const)('only explains missing full results for a completed step, outcome %s',outcome=>{
    const html=renderToStaticMarkup(<GenericToolCard {...recordedStep({...step,outcome},[])} onOpen={()=>{}} onGraph={()=>{}}/>);
    expect(html.includes('full results weren')).toBe(outcome==='completed');
  });
  it('reports recorded refusals and failures without inventing a reason or duration',()=>{
    const refused={...step,outcome:'failed' as const,refusal:'Scope denied'};
    expect(stepSummary([step,refused])).toContain('Searched evidence 2×');
    expect(stepSummary([step,refused])).toContain('1 refused');
    const html=renderToStaticMarkup(<GenericToolCard {...recordedStep(refused,[])} onOpen={()=>{}} onGraph={()=>{}} />);
    expect(html).toContain('Scope denied');expect(html).not.toContain('duration');
  });
  it('uses only exact known plugin/tool pairs for same-origin runtime cards',()=>{
    expect(cardRequest(step)).toBe('/api/assistant/cards/tool-search-evidence');
    expect(cardRequest({...step,plugin:'https://evil.test/script'})).toBeNull();
    expect(cardRequest({...step,call:{...step.call,tool:'inspect_object'}})).toBeNull();
    expect(cardRequest({...step,plugin:null})).toBeNull();
  });
  it('requests the query_objects card only from its own plugin',()=>{
    const queried={...step,plugin:'harbor/tool-query-objects',tool_version:'query-objects-v1',call:{...step.call,tool:'query_objects'}};
    expect(cardRequest(queried)).toBe('/api/assistant/cards/tool-query-objects');
    expect(cardRequest({...queried,plugin:'harbor/tool-search-evidence'})).toBeNull();
    expect(stepSummary([queried,queried])).toBe('Queried objects 2×');
  });
  it.each([
    ['analyze_path','harbor/tool-analyze-path','tool-analyze-path','Found a path'],
    ['compare_objects','harbor/tool-compare-objects','tool-compare-objects','Compared two objects'],
    ['suggest_graph_view','harbor/tool-suggest-graph-view','tool-suggest-graph-view','Suggested a graph view'],
  ] as const)('requests the %s card only from its own plugin and labels its steps',(tool,plugin,route,label)=>{
    const graphStep={...step,plugin,call:{...step.call,tool}};
    expect(stepRegistry.get(tool)).toEqual({plugin,route,label});
    expect(cardRequest(graphStep)).toBe(`/api/assistant/cards/${route}`);
    expect(cardRequest({...graphStep,plugin:'harbor/tool-search-evidence'})).toBeNull();
    expect(stepSummary([graphStep,graphStep])).toBe(`${label} 2×`);
  });
  it('passes a graph view from a card up to the app only when the graph would accept it',()=>{
    const shown:unknown[]=[];
    const show=(view:unknown)=>{shown.push(view);};
    for (const view of [{kind:'objects',ids:[]},{kind:'objects',ids:['A','A']},{kind:'objects',ids:['A'],layout:'force'},
      {kind:'path',source:'A',target:'A',maxHops:4,followDirection:false},{kind:'path',source:'A',target:'B',maxHops:7,followDirection:false},
      {kind:'compare',left:'A',right:''},{kind:'hide',ids:['A']},'objects',null,undefined])
      expect(cardGraphView(view,show)).toBe(false);
    expect(shown).toEqual([]);
    expect(cardGraphView({kind:'compare',left:'A',right:'B'},show)).toBe(true);
    expect(shown).toEqual([{kind:'compare',left:'A',right:'B'}]);
  });
  it('routes reviewed registry additions through the same card and summary interface',()=>{
    stepRegistry.set('qa_tool',{plugin:'qa/tool',route:'tool-qa',label:'Read QA'});
    try {
      const custom={...step,plugin:'qa/tool',call:{...step.call,tool:'qa_tool'}};
      expect(cardRequest(custom)).toBe('/api/assistant/cards/tool-qa');
      expect(stepSummary([custom])).toBe('Read QA 1×');
    }finally{stepRegistry.delete('qa_tool');}
  });
  it('renders old query_objects and inspect_object inputs exactly as before',()=>{
    expect(readableInput(parsedCall(oldQuery))).toBe(
      '{\n  "tool": "query_objects",\n  "offset": 25,\n  "object_set": "{\\"kind\\":\\"base\\",\\"types\\":[\\"person\\"]}"\n}');
    expect(readableInput(parsedCall(oldInspect))).toBe('{\n  "tool": "inspect_object",\n  "object_id": "person-1"\n}');
  });
  it('reads graph-tool fields missing from old calls as their defaults',()=>{
    expect(parsedCall(oldInspect)).toMatchObject({object_set:'',other_object_id:'',max_hops:0,follow_direction:false,object_ids:[]});
    const explicit=parsedCall({...oldInspect,object_set:'',other_object_id:'',max_hops:0,follow_direction:false,object_ids:[]});
    expect(readableInput(explicit)).toBe(readableInput(parsedCall(oldInspect)));
  });
  it('shows graph-tool inputs once they differ from their defaults',()=>{
    const path=JSON.parse(readableInput(parsedCall({...storedCall,tool:'analyze_path',object_id:'a',other_object_id:'b',max_hops:3,follow_direction:true})));
    expect(path).toEqual({tool:'analyze_path',object_id:'a',other_object_id:'b',max_hops:3,follow_direction:true});
    const view=JSON.parse(readableInput(parsedCall({...storedCall,tool:'suggest_graph_view',object_ids:['a','b']})));
    expect(view).toEqual({tool:'suggest_graph_view',object_ids:['a','b']});
  });
  it('accepts graph-tool inputs within the loose contract bounds and rejects any beyond them',()=>{
    const ids=(count:number,length=8)=>Array.from({length:count},(_,index)=>String(index).padStart(length,'0'));
    expect(parsedCall({...storedCall,tool:'analyze_path',max_hops:99,object_ids:ids(50,80),other_object_id:'o'.repeat(80)}).max_hops).toBe(99);
    for (const call of [{max_hops:100},{max_hops:-1},{max_hops:1.5},{object_ids:ids(51)},{object_ids:['']},{object_ids:['o'.repeat(81)]},
      {other_object_id:'o'.repeat(81)},{follow_direction:'yes'}])
      expect(()=>parsedCall({...storedCall,tool:'analyze_path',...call})).toThrow();
  });
  it('rejects unknown module shape, wrong plugin and unsupported historical versions',()=>{
    const module={plugin:step.plugin,supportedToolVersions:['analytical-tools-v8'],Card:()=>null};
    expect(parseCardModule(module,step)?.Card).toBe(module.Card);
    expect(parseCardModule({...module,plugin:'another'},step)).toBeNull();
    expect(parseCardModule({...module,Card:'not a component'},step)).toBeNull();
    expect(parseCardModule(module,{...step,tool_version:'analytical-tools-v4'})).toBeNull();
  });
});
