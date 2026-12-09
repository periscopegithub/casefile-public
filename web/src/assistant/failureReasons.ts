import type {ComposerMode} from './commands';

// The codes of src/harbor/chat_failures.py; the server may add codes, which show as unexpected.
type FailureCode = 'mode_unavailable' | 'ai_unavailable' | 'admin_stopped' | 'ai_paused' | 'allowance_exhausted' | 'provider_failed'
  | 'answer_rejected' | 'limit_reached' | 'context_invalid' | 'interrupted' | 'access_revoked' | 'unexpected';
export type FailureAction = 'evidence' | 'status' | 'context';
export type Failure = {readonly reason: string; readonly hint: string; readonly actions: readonly FailureAction[]};
export type NextSteps = {
  readonly locked: boolean; readonly mode: ComposerMode; readonly aiReady: boolean; readonly attached: number;
  readonly onSwitchToEvidence: () => void; readonly onOpenStatus: () => void; readonly onChangeContext: () => void;
  readonly onRemoveObjects: () => void; readonly onTryAskAI: () => void;
};

const failures = {
  mode_unavailable: {reason: "This mode isn't available in this assistant.", hint: '', actions: ['evidence']},
  ai_unavailable: {reason: "Organisation AI isn't available right now.", hint: '', actions: ['evidence', 'status']},
  admin_stopped: {reason: 'Your AI administrator changed Organisation AI while this ran.', hint: '', actions: []},
  ai_paused: {reason: 'Organisation AI is paused until your AI administrator tests it.', hint: '', actions: ['evidence', 'status']},
  allowance_exhausted: {reason: "Today's AI allowance is used up.", hint: '', actions: ['evidence']},
  provider_failed: {reason: "The AI provider didn't return a usable answer.", hint: '', actions: ['evidence']},
  answer_rejected: {reason: "The answer failed Ontograph's citation checks, so it isn't shown.", hint: 'Try a narrower question.', actions: []},
  limit_reached: {reason: 'The question needed more steps than one turn allows.', hint: 'Try a narrower question.', actions: []},
  context_invalid: {reason: "The attached context couldn't be used.", hint: '', actions: ['context']},
  interrupted: {reason: 'The turn was interrupted before it finished.', hint: '', actions: []},
  access_revoked: {reason: 'Your access changed while this ran.', hint: "Ask a system admin about your Team's access.", actions: []},
  unexpected: {reason: 'Something went wrong.', hint: '', actions: []},
} satisfies Record<FailureCode, Failure>;
const known: ReadonlyMap<string, Failure> = new Map(Object.entries(failures));

export const failureActions: Readonly<Record<FailureAction, string>> = {
  evidence: 'Switch to Search evidence', status: 'Open AI status', context: 'Change context',
};
export function failureReason(code: string): Failure {
  return known.get(code) ?? failures.unexpected;
}
