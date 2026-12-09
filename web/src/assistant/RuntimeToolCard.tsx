import * as React from 'react';
import type {StepInput} from '../copilot/uiActions';
import {GenericToolCard} from './GenericToolCard';
import {showOnGraphStep} from './showOnGraph';
import {cardGraphView, loadToolCard} from './toolCards';
import type {ToolStep, ToolCardProps, ToolCardModule} from './toolCardContract';
import './cards.css';

type Props=Omit<ToolCardProps,'runtime'|'onGraph'|'onShowOnGraph'> & {readonly step:ToolStep;readonly onRunStep:(input:StepInput)=>void};
type State={readonly kind:'loading'}|{readonly kind:'generic';readonly unavailable:boolean}|{readonly kind:'ready';readonly module:ToolCardModule};
export function RuntimeToolCard(props: Props) {
  return <CardForStep key={JSON.stringify([props.step.plugin,props.step.tool_version,props.step.call.tool])} {...props} />;
}
function CardForStep({onRunStep,step,...recorded}:Props) {
  const [state,setState]=React.useState<State>({kind:'loading'});
  const [refusedView,setRefusedView]=React.useState(false);
  React.useEffect(()=>{
    let active=true;
    void loadToolCard(step).then(module=>{if(active)setState(module?{kind:'ready',module}:{kind:'generic',unavailable:false});},
      ()=>{if(active)setState({kind:'generic',unavailable:true});});
    return ()=>{active=false;};
  },[step.plugin,step.tool_version,step.call.tool]);
  const onGraph=(id:string)=>onRunStep({label:'Show in graph',action:'open_graph',params:{object_ids:[id]}});
  const offer=(view:unknown)=>setRefusedView(!cardGraphView(view,shown=>onRunStep(showOnGraphStep(shown))));
  const fallback=<GenericToolCard {...recorded} onGraph={onGraph}/>;
  switch(state.kind) {
    case 'loading': return <>{fallback}<p className="text-sm text-muted-foreground">Loading tool card…</p></>;
    case 'generic': return <>{state.unavailable&&<p className="text-sm text-muted-foreground">Card unavailable. Showing the recorded fields.</p>}{fallback}</>;
    case 'ready': return <><CardBoundary fallback={fallback}><state.module.Card {...recorded} runtime={React} onGraph={onGraph} onShowOnGraph={offer}/></CardBoundary>
      {refusedView&&<p className="text-sm text-destructive" role="alert">This graph view is unavailable.</p>}</>;
    default: {const exhaustive:never=state;return exhaustive;}
  }
}
class CardBoundary extends React.Component<{readonly children:React.ReactNode;readonly fallback:React.ReactNode},{readonly failed:boolean}> {
  override state={failed:false};
  static getDerivedStateFromError(): {readonly failed:boolean} {return {failed:true};}
  override render() {
    return this.state.failed?<><p className="text-sm text-muted-foreground">Card unavailable. Showing the recorded fields.</p>{this.props.fallback}</>:this.props.children;
  }
}
