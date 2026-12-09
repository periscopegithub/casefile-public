import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { AnalyticalReference } from "../assistant/analyticalContracts";
import { ChatRun } from "../assistant/ChatRun";
import { isHiddenTurn } from "../assistant/chatContracts";
import type { ChatTurn, HiddenTurn } from "../assistant/chatContracts";
import { EmptyState } from "../assistant/EmptyState";
import type { NextSteps } from "../assistant/failureReasons";
import type { Run } from "../assistant/runContracts";
import type { SourceDescriptor } from "../assistant/sourceTabs";
import type { TraceTarget } from "../assistant/ToolActivity";
import { transcriptTarget } from "../assistant/transcriptKeys";
import { buttonVariants } from "../ui/button";
import type { AnswerOrigin } from "../proposals/proposalDraft";
import { useCoPilot } from "./copilotState";
import { NextStepChips } from "./NextStepChips";
import type { StepInput } from "./uiActions";

type Props = {
  readonly nextSteps: NextSteps;
  readonly reasonId: string;
  readonly helpNoticeId: string;
  readonly onRunStep: (input: StepInput, origin?: AnswerOrigin) => void;
  readonly onReference: (run: Run, reference: AnalyticalReference) => void;
  readonly onSource: (tab: SourceDescriptor) => void;
  readonly onEdit: (turn: ChatTurn) => void;
  readonly composerInput: () => HTMLTextAreaElement | null;
};

function HiddenTurnNotice({ turn, position, size, tabStop }: {
  readonly turn: HiddenTurn; readonly position: number; readonly size: number; readonly tabStop: boolean;
}) {
  return (
    <article aria-label={`Turn ${turn.sequence}`} aria-posinset={position} aria-setsize={size} tabIndex={tabStop ? 0 : -1}
      className="chat-turn my-2 scroll-mt-2 rounded-md border border-dashed border-border px-3 py-2 text-sm text-muted-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring">
      {turn.notice}
    </article>
  );
}

export function CoPilotTranscript(props: Props) {
  const state = useCoPilot();
  const { chat, personal, composer } = state;
  const transcript = useRef<HTMLDivElement>(null);
  const feed = useRef<HTMLDivElement>(null);
  const hintId = useId();
  const turns = chat.detail?.turns ?? [];
  const conversationId = chat.detail?.conversation.id ?? "";
  const turnsKey = useMemo(() => JSON.stringify(turns), [turns]);
  const [renderedKey, setRenderedKey] = useState(turnsKey);
  useEffect(() => {
    const frame = requestAnimationFrame(() => setRenderedKey(turnsKey));
    return () => cancelAnimationFrame(frame);
  }, [turnsKey]);
  const [tabStop, setTabStop] = useState("");
  const stopId = turns.some(turn => turn.id === tabStop) ? tabStop : turns.at(-1)?.id;
  const [latestFor, setLatestFor] = useState("");
  useEffect(() => { setLatestFor(""); }, [conversationId]);
  const finished = state.finished;
  useEffect(() => {
    if (!finished) return;
    const turn = turns.find(item => item.id === finished.turnId);
    if (turn && !isHiddenTurn(turn) && turn.run.status === "completed" && !newestEndVisible()) setLatestFor(conversationId);
  }, [finished]);
  useEffect(() => {
    if (state.sent > 0 && transcript.current) transcript.current.scrollTop = transcript.current.scrollHeight;
  }, [state.sent]);

  let answered = -1;
  turns.forEach((turn, index) => { if (!isHiddenTurn(turn) && turn.run.status === "completed") answered = index; });
  const answer = turns[answered];
  const latest = answer && !isHiddenTurn(answer) ? answer : null;
  const steps = latest?.run.analytical_result?.next_steps ?? [];
  const [chipHost, setChipHost] = useState<HTMLElement | null>(null);
  useLayoutEffect(() => {
    const host = answered >= 0 ? articles()[answered] ?? null : null;
    setChipHost(current => current === host ? current : host);
  });

  function articles() { return [...feed.current?.querySelectorAll<HTMLElement>(":scope > article") ?? []]; }
  function newestEndVisible() {
    const view = transcript.current?.getBoundingClientRect(), newest = articles().at(-1)?.getBoundingClientRect();
    return !view || !newest || newest.bottom <= view.bottom + 1;
  }
  function jumpToLatest() {
    const newest = articles().at(-1);
    setLatestFor("");
    newest?.scrollIntoView({ block: "start" });
    newest?.focus({ preventScroll: true });
  }
  function showTurn(turnId: string) {
    const article = articles()[turns.findIndex(turn => turn.id === turnId)];
    article?.scrollIntoView({ block: "start" });
    article?.focus({ preventScroll: true });
  }
  const aiReady = personal?.ready === true;
  function rerunFor(turn: ChatTurn) {
    const waitsForAI = turn.run.mode !== "evidence_search" && !aiReady;
    const ready = !chat.busy && !chat.loading && !state.blocked && !waitsForAI;
    const blocked = state.processing || state.limited;
    return { blocked, describedBy: [blocked ? props.helpNoticeId : "", waitsForAI ? props.reasonId : ""].filter(Boolean).join(" ") || undefined,
      onEdit: () => { if (ready) props.onEdit(turn); },
      onRerun: async () => {
        if (!ready) return;
        await state.send({ question: turn.run.question, mode: turn.run.mode === "evidence_search" ? "evidence_search" : "personal",
          selected_ids: turn.selected_objects.map(object => object.id), analytical_context: turn.run.analytical_context ?? null,
          source_turn_id: turn.id, source_relation: "regenerate" }, "resend");
      } };
  }
  const origin = (turn: ChatTurn): AnswerOrigin =>
    ({ kind: "assistant", conversation_id: conversationId, turn_id: turn.id, sequence: turn.sequence });

  return (
    <div ref={transcript} className="chat-transcript relative min-h-0 flex-1 overflow-y-auto px-3"
      onScroll={() => { if (latestFor && newestEndVisible()) setLatestFor(""); }}>
      {chat.error && <div className="flex flex-col items-start gap-2 py-3">
        <p className="text-sm text-destructive" role="alert">{chat.error}</p>
        <button type="button" className={buttonVariants({ variant: "outline", size: "sm" })} disabled={chat.busy || chat.loading}
          onClick={() => void chat.session.start()}>Refresh conversation</button></div>}
      {chat.loading && <p className="py-3 text-sm text-muted-foreground" role="status">Loading your conversation…</p>}
      {(!chat.loading || chat.detail !== null) && <>
        {turns.length === 0 && <EmptyState mode={composer.mode} />}
        {turns.length > 0 && <>
          <p id={hintId} className="sr-only">Page Up and Page Down move between turns.</p>
          <div ref={feed} role="feed" className="chat-feed flex flex-col divide-y divide-border" aria-label="Conversation turns"
            aria-describedby={hintId} aria-busy={renderedKey !== turnsKey}
            onFocus={event => {
              const id = turns[articles().findIndex(article => article.contains(event.target))]?.id;
              if (id) setTabStop(id);
            }}
            onKeyDown={event => {
              const target = event.target, items = articles();
              if (event.defaultPrevented || !(target instanceof Element) || target.closest("input, select, textarea")) return;
              const next = transcriptTarget(event, items.findIndex(item => item.contains(target)), items.length);
              const article = typeof next === "number" ? items[next] : undefined;
              const destination = article ?? (next === "before" ? state.overlay.trigger.current
                : next === "after" ? props.composerInput() : null);
              if (!destination) return;
              event.preventDefault();
              article?.scrollIntoView({ block: "start" });
              destination.focus({ preventScroll: Boolean(article) });
            }}>
            {turns.map((turn, index) => {
              const feedPosition = { position: index + 1, size: turns.length, tabStop: turn.id === stopId };
              if (isHiddenTurn(turn)) return <HiddenTurnNotice key={turn.id} turn={turn} {...feedPosition} />;
              return <ChatRun key={turn.id} run={turn.run} turn={turn} conversationId={conversationId} busy={chat.busy}
                visible={state.visible} aiReady={aiReady} rerun={rerunFor(turn)} feed={feedPosition} nextSteps={props.nextSteps}
                onRunStep={props.onRunStep} onPropose={state.propose}
                onReference={reference => props.onReference(turn.run, reference)}
                onObject={objectId => props.onSource({ kind: "object", objectId })}
                onInspect={(target: TraceTarget) => props.onSource({ kind: "trace", runId: target.scope.runId,
                  turnId: target.scope.turnId, sequence: target.sequence })}
                onInspectEvidence={evidenceIndex => props.onSource({ kind: "evidence-step", runId: turn.run.id, index: evidenceIndex })}
                onCancel={() => chat.session.cancel(turn.id)} onSource={showTurn} />;
            })}
          </div>
          {chipHost && latest && steps.length > 0 && createPortal(
            <div className="px-0 pb-3">
              <NextStepChips steps={steps} askBlocked={state.blocked}
                onSelect={item => props.onRunStep(item, origin(latest))} />
            </div>, chipHost)}
        </>}
        {latestFor !== "" && latestFor === conversationId &&
          <button type="button" className={`${buttonVariants({ variant: "outline", size: "sm" })} sticky bottom-2 left-full my-2`}
            onClick={jumpToLatest}>Latest answer <span aria-hidden="true">↓</span></button>}
      </>}
    </div>
  );
}
