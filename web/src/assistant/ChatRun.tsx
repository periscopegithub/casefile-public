import { ArrowUpRight, BookOpen } from "lucide-react";
import { useId, useState } from "react";
import { VIEW_LABELS } from "../copilot/viewContextContract";
import type { StepInput } from "../copilot/uiActions";
import type { AnswerOrigin, ProposalDraft } from "../proposals/proposalDraft";
import type { AnalyticalReference } from "./analyticalContracts";
import type { AnalyticalTrace } from "./analyticalTrace";
import type { AskedFrom, ChatTurn } from "./chatContracts";
import { FailureNotice } from "./FailureNotice";
import type { NextSteps } from "./failureReasons";
import { graphSuggestions } from "./graphSuggestions";
import type { Explainer } from "./NoEvidenceExplainer";
import { AnswerConversation, answerRenderer } from "./registry";
import type { Run } from "./runContracts";
import { showOnGraphStep } from "./showOnGraph";
import { EvidenceToolActivity, PersonalToolActivity, type TraceTarget } from "./ToolActivity";
import { TurnControls, TurnElapsed, type TurnRerun } from "./TurnControls";

type Props = {
  readonly run: Run;
  readonly turn: ChatTurn;
  readonly conversationId: string;
  readonly busy: boolean;
  readonly visible: boolean;
  readonly aiReady: boolean;
  readonly rerun: TurnRerun;
  readonly feed: { readonly position: number; readonly size: number; readonly tabStop: boolean };
  readonly nextSteps: NextSteps;
  readonly onRunStep: (input: StepInput, origin?: AnswerOrigin) => void;
  readonly onPropose: (draft: ProposalDraft) => void;
  readonly onReference: (reference: AnalyticalReference) => void;
  readonly onObject: (objectId: string) => void;
  readonly onInspect: (target: TraceTarget) => void;
  readonly onInspectEvidence: (index: number) => void;
  readonly onCancel: () => Promise<void>;
  readonly onSource: (turnId: string) => void;
};
const CITATION = /("?\[\[[^\]]*\]\]"?)/;
const TURN_CLASSES = "chat-turn relative flex scroll-mt-2 flex-col gap-3 py-4 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring "
  + "[&_.chat-status]:text-xs [&_.chat-status]:text-muted-foreground [&_.error]:text-[hsl(0_91%_71%)] [&_.muted]:text-muted-foreground "
  + "[&_.error-token]:rounded [&_.error-token]:bg-destructive/10 [&_.error-token]:px-1 [&_.error-token]:font-mono "
  + "[&_.secondary]:rounded-md [&_.secondary]:border [&_.secondary]:border-border [&_.secondary]:bg-card [&_.secondary]:px-2.5 "
  + "[&_.secondary]:py-1 [&_.secondary]:text-xs [&_.secondary]:text-foreground [&_.secondary:hover]:bg-muted [&_.secondary:disabled]:opacity-50";
const LINK_BUTTON = "inline-flex items-center gap-1 rounded-md border border-border bg-card px-2 py-1 text-xs text-foreground hover:bg-muted";

export function ErrorText({ message }: { readonly message: string }) {
  return <>{message.split(CITATION).map((part, index) => index % 2 ? <span key={index} className="error-token">{part}</span> : part)}</>;
}

export function askedFromText(asked: AskedFrom): string {
  const place = asked.title || VIEW_LABELS[asked.view];
  if (asked.object_count === 0) return `Asked from: ${place}`;
  return `Asked from: ${place} · ${asked.object_count === 1 ? "1 entity" : `${asked.object_count} entities`}`;
}

const statuses = { queued: "Queued", running: "Investigating", completed: "Complete", failed: "Failed", cancelled: "Cancelled" } satisfies Record<Run["status"], string>;
const relations = { edit: "Edited from", regenerate: "Rerun of" } satisfies Record<NonNullable<ChatTurn["source"]>["relation"], string>;

export function ChatRun({ run, turn, conversationId, busy, visible, aiReady, rerun, feed, nextSteps, onRunStep, onPropose, onReference,
  onObject, onInspect, onInspectEvidence, onCancel, onSource }: Props) {
  const headingId = useId();
  const active = run.status === "queued" || run.status === "running";
  const Answer = answerRenderer(run.mode);
  const [trace, setTrace] = useState<AnalyticalTrace | null>(null);
  const suggestions = run.status === "completed" ? graphSuggestions(trace) : [];
  const failure = run.status === "failed" || run.status === "cancelled" ? turn.failure_code : null;
  const origin: AnswerOrigin = { kind: "assistant", conversation_id: conversationId, turn_id: turn.id, sequence: turn.sequence };
  const source = turn.source;
  const sourceLabel = source && `${relations[source.relation]} ${source.sequence === null ? "an earlier turn" : `turn ${source.sequence}`}`;
  const explainer: Explainer | undefined = run.status === "completed" ? { objects: turn.selected_objects.length,
    runs: run.analytical_context?.runs ?? [], next: nextSteps, tools: run.mode === "personal"
      ? trace?.tools.flatMap(step => step.refusal ? [] : [step.call.tool]) ?? [] : run.steps.map(step => step.tool) } : undefined;
  return <article className={TURN_CLASSES} aria-labelledby={headingId} aria-posinset={feed.position} aria-setsize={feed.size}
    tabIndex={feed.tabStop ? 0 : -1}>
    <h3 id={headingId} className="sr-only">{`Turn ${turn.sequence}`}</h3>
    <div className="chat-question flex flex-col gap-1 rounded-lg bg-muted/40 p-3">
      <span className="chat-speaker text-xs font-semibold text-muted-foreground">You</span>
      {turn.asked_from && <p className="chat-asked-from text-xs text-muted-foreground">{askedFromText(turn.asked_from)}</p>}
      {source && <p className="chat-source text-xs text-muted-foreground">{source.sequence !== null
        ? <button type="button" className="underline underline-offset-2 hover:text-foreground" onClick={() => onSource(source.turn_id)}>{sourceLabel}</button>
        : sourceLabel}</p>}
      <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">{run.question}</p>
      {turn.selected_objects.length > 0 && <div className="chat-context-links flex flex-wrap gap-1.5" aria-label="Context used for this question">
        {turn.selected_objects.map(object => <button key={object.id} type="button" className={LINK_BUTTON} aria-label={`Inspect object: ${object.name}`}
          onClick={() => onObject(object.id)}>{object.name}<ArrowUpRight size={14} aria-hidden="true" /></button>)}
      </div>}
    </div>
    <div className="chat-response flex min-w-0 flex-col gap-3">
      <div className="chat-run-heading flex items-center gap-2 text-sm"><BookOpen size={16} aria-hidden="true" className="text-primary" />
        <strong>{run.mode === "personal" ? `Organisation AI · ${run.model}` : run.mode === "live" ? "Live AI" : "Search evidence · no AI"}</strong>
      </div>
      <p className="chat-status">{statuses[run.status]}</p>
      {active && <div className="chat-pending flex flex-col gap-1 text-muted-foreground"><p>Working in the background. You can keep working.</p>
        <TurnElapsed run={run} /></div>}
      {run.status === "cancelled" && !failure && <p className="muted">This investigation was cancelled. You can send another question.</p>}
      {failure ? <FailureNotice code={failure} next={nextSteps} details={run.error ? <ErrorText message={run.error} /> : null} />
        : (run.error || run.status === "failed") && <p className="error"><ErrorText message={run.error || "Investigation failed. Try sending your question again."} /></p>}
      <TurnControls run={run} editable historyOnly={false} busy={busy} aiReady={aiReady} onCancel={onCancel} rerun={rerun} />
      {!!run.analytical_context?.runs.length && <section aria-label="Published runs used for this question"><h4>Pinned published runs</h4>
        <ul className="list-disc pl-5">{run.analytical_context.runs.map(item =>
          <li key={item.run_id}>Summary {item.summary_id} · run <code>{item.run_id}</code></li>)}</ul></section>}
      <AnswerConversation.Provider value={conversationId}>
        <Answer run={run} turn={turn} historyOnly={false} explainer={explainer} canDraft={!busy && run.status === "completed"}
          onReference={onReference} onPropose={onPropose} />
      </AnswerConversation.Provider>
      {turn.related_objects.length > 0 && <section className="flex flex-col gap-1.5"><h4>Explore related objects</h4>
        <div className="chat-context-links flex flex-wrap gap-1.5">
          {turn.related_objects.map(object => {
            const label = `Show in graph: ${object.name}`;
            return <button key={object.id} type="button" className={LINK_BUTTON}
              onClick={() => onRunStep({ label, action: "open_graph", params: { object_ids: [object.id] } })}>{label}<ArrowUpRight size={14} aria-hidden="true" /></button>;
          })}
        </div></section>}
      {suggestions.length > 0 && <section aria-label="Suggested graph views" className="flex flex-col gap-1.5"><h4>Suggested graph views</h4>
        <div className="chat-context-links flex flex-wrap gap-1.5">
          {suggestions.map(view => {
            const step = showOnGraphStep(view);
            return <button key={JSON.stringify(view)} type="button" className={LINK_BUTTON} onClick={() => onRunStep(step, origin)}>
              {step.label}<ArrowUpRight size={14} aria-hidden="true" /></button>;
          })}
        </div></section>}
      {run.mode === "personal" && <PersonalToolActivity scope={{ conversationId, turnId: turn.id, runId: run.id }} run={run} visible={visible}
        onOpen={onReference} onRunStep={input => onRunStep(input)} onInspect={onInspect} onTrace={setTrace} />}
      {run.mode !== "personal" && <EvidenceToolActivity run={run} onOpen={onReference} onInspect={onInspectEvidence} />}
    </div>
  </article>;
}
