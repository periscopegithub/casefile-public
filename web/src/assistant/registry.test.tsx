import {renderToStaticMarkup} from 'react-dom/server';
import {expect,it} from 'vitest';
import {answer,reference,context,step,command,answerRenderer,referenceRenderer,contextRenderer} from './registry';
import {controlRun} from './turnControlsFixtures';
it('registers answer modes, reference kinds, exact plugin context, tools and commands',()=>{
  expect([...answer.keys()]).toEqual(['evidence_search','live','personal']);
  expect([...reference.keys()]).toEqual(['evidence','source','summary','comparison']);
  expect([...context.keys()]).toEqual(['harbor/assistant-core']);
  expect(step.has('search_evidence')).toBe(true);expect(command.has('graph')).toBe(true);
});
it('uses explicit unknown-renderer fallbacks without interpreting or dropping saved data',()=>{
  const Answer=answerRenderer('future'),Reference=referenceRenderer('future'),Context=contextRenderer('future'),Pinned=contextRenderer('harbor/context-pinned-runs');
  expect(renderToStaticMarkup(<Answer run={controlRun} historyOnly={false} canDraft={false} onReference={()=>{}} onPropose={()=>{}}/>)).toContain('Answer renderer unavailable');
  expect(renderToStaticMarkup(<Reference reference={{kind:'evidence',id:'ref',evidence_id:'E1',locator:'line 1',quote:'Exact source'}} busy={false} onReference={()=>{}} onDownload={()=>{}}/>)).toContain('Reference renderer unavailable');
  expect(renderToStaticMarkup(<Context objects={[]} disabled={false} onRemoveObject={()=>{}}/>)).toContain('Context renderer unavailable');
  expect(renderToStaticMarkup(<Pinned objects={[]} disabled={false} onRemoveObject={()=>{}}/>)).toContain('Context renderer unavailable');
});
