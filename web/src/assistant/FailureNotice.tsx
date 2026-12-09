import type {ReactNode} from 'react';
import {failureActions, failureReason, type NextSteps} from './failureReasons';

export function FailureNotice({code, details, next}: {
  readonly code: string; readonly details: ReactNode; readonly next?: NextSteps | undefined;
}) {
  const failure = failureReason(code);
  return <div className="error assistant-failure">
    <p className="whitespace-pre-wrap"><strong>{failure.reason}</strong>{failure.hint && ` ${failure.hint}`}</p>
    {details && <p className="mt-2 whitespace-pre-wrap">Details: {details}</p>}
    {next && failure.actions.length > 0 && <div className="assistant-next-steps mt-2 flex flex-wrap gap-2">{failure.actions.map(action => {
      const run = {evidence: next.onSwitchToEvidence, status: next.onOpenStatus, context: next.onChangeContext}[action];
      return <button key={action} type="button" className="secondary" disabled={next.locked} onClick={() => run()}>{failureActions[action]}</button>;
    })}</div>}
  </div>;
}
