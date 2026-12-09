import { Suspense, lazy, useId, useRef } from "react";
import type { ReactNode, Ref } from "react";
import { flushSync } from "react-dom";
import { useNavigate } from "react-router";
import { History, SquarePen } from "lucide-react";
import { useSession } from "../api/session";
import { AIStatusPill } from "../assistant/AIStatusPill";
import type { AnalyticalReference } from "../assistant/analyticalContracts";
import { AssistantLayers } from "../assistant/AssistantLayers";
import type { ChatTurn } from "../assistant/chatContracts";
import { isHiddenTurn } from "../assistant/chatContracts";
import type { NextSteps } from "../assistant/failureReasons";
import { citationNumber, citedReferences, evidenceReferences } from "../assistant/referenceText";
import type { Run } from "../assistant/runContracts";
import { SourcePane } from "../assistant/SourcePane";
import { TurnAnnouncer } from "../assistant/TurnAnnouncer";
import type { SourceContent } from "../assistant/SourcePane";
import { sourceScope, sourceTabKey, usePrunedSourceScopes, useSourceTabs } from "../assistant/sourceTabs";
import type { SourceDescriptor } from "../assistant/sourceTabs";
import { organisationState } from "../personalAI";
import type { AnswerOrigin } from "../proposals/proposalDraft";
import { href } from "../router/routes";
import { useCoPilotPane } from "../shell/CoPilotPane";
import { Button, buttonVariants } from "../ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "../ui/tooltip";
import { CoPilotComposer } from "./CoPilotComposer";
import { CoPilotContext, useCoPilot, useCoPilotState } from "./copilotState";
import { CoPilotTranscript } from "./CoPilotTranscript";
import { CONVERSATIONS_ID, ConversationsOverlay } from "./ConversationsOverlay";
import { QuickAskRow } from "./QuickAskRow";
import type { StepInput } from "./uiActions";
import { useSuggestions } from "./useSuggestions";
import { useCurrentView } from "./viewContext";

const ProposalDialog = lazy(() => import("../proposals/ProposalDialog").then(module => ({ default: module.ProposalDialog })));

export function CoPilotProvider({ children }: { readonly children: ReactNode }) {
  const { open, searchRequest } = useCoPilotPane();
  const state = useCoPilotState(open, searchRequest);
  return (
    <CoPilotContext.Provider value={state}>
      {children}
      <TurnAnnouncer detail={state.chat.detail} onFinish={state.onFinish} />
      {state.proposal && <Suspense fallback={null}>
        <ProposalDialog draft={state.proposal} onClose={state.closeProposal} />
      </Suspense>}
    </CoPilotContext.Provider>
  );
}

function HeaderButton({ label, children, ...props }: {
  readonly label: string; readonly children: ReactNode; readonly disabled?: boolean; readonly onClick: () => void;
  readonly ref?: Ref<HTMLButtonElement>; readonly "aria-expanded"?: boolean; readonly "aria-controls"?: string;
}) {
  return (
    <Tooltip>
      <TooltipTrigger render={<Button variant="ghost" size="icon-sm" aria-label={label} {...props} />}>{children}</TooltipTrigger>
      <TooltipContent side="bottom">{label}</TooltipContent>
    </Tooltip>
  );
}

export function CoPilotHeaderActions() {
  const { chat, overlay, newConversation } = useCoPilot();
  return (
    <>
      <HeaderButton label="New conversation" disabled={chat.busy || chat.loading} onClick={newConversation}>
        <SquarePen aria-hidden="true" />
      </HeaderButton>
      <HeaderButton label="Conversations" ref={overlay.trigger} aria-expanded={overlay.open} aria-controls={CONVERSATIONS_ID}
        onClick={() => overlay.setOpen(!overlay.open)}>
        <History aria-hidden="true" />
      </HeaderButton>
    </>
  );
}

function references(run: Run): readonly AnalyticalReference[] {
  return run.analytical_result ? citedReferences(run.analytical_result) : run.result ? evidenceReferences(run.result) : [];
}

export function CoPilotChat() {
  const state = useCoPilot();
  const { chat, composer, personal, overlay } = state;
  const { session } = useSession();
  const navigate = useNavigate();
  const reasonId = useId(), helpNoticeId = useId();
  const root = useRef<HTMLElement>(null);
  const staffId = session.user.staff_id;
  const sources = useSourceTabs(sourceScope(staffId, chat.selectedId));
  usePrunedSourceScopes(staffId, chat);
  const sourceTrigger = useRef<HTMLButtonElement>(null);
  const suggestions = useSuggestions(useCurrentView(), state.visible);
  const turns = (chat.detail?.turns ?? []).filter((turn): turn is ChatTurn => !isHiddenTurn(turn));
  const aiReady = personal?.ready === true;
  const locked = chat.busy;
  const personalUnavailable = composer.mode === "personal" && !aiReady;
  const canSend = !locked && !personalUnavailable && !chat.loading && !state.blocked && composer.question.trim().length >= 3;

  const composerInput = () => root.current?.querySelector<HTMLTextAreaElement>(".chat-composer textarea:not(:disabled)") ?? null;
  function focusComposer(selector: string) { root.current?.querySelector<HTMLElement>(`.chat-composer ${selector}`)?.focus(); }
  function fillComposer(text: string) {
    flushSync(() => composer.setQuestion(text));
    const input = composerInput();
    input?.focus();
    input?.setSelectionRange(text.length, text.length);
  }
  function addSource(tab: SourceDescriptor) { overlay.setOpen(false); sources.add(tab); }
  function runStep(input: StepInput, origin?: AnswerOrigin) { sources.hide(); void state.runStep(input, origin); }
  function openReference(run: Run, reference: AnalyticalReference) {
    const index = references(run).findIndex(item => item.id === reference.id);
    if (index >= 0) addSource({ kind: "reference", runId: run.id, referenceIndex: index });
  }
  function hideSources() { sources.hide(); sourceTrigger.current?.focus(); }
  function editTurn(turn: ChatTurn) {
    composer.setEditing({ turnId: turn.id, sequence: turn.sequence,
      analyticalContext: turn.run.analytical_context ?? null });
    composer.setMode(turn.run.mode === "evidence_search" ? "evidence_search" : "personal");
    composer.setObjects(turn.selected_objects.slice(0, 5));
    fillComposer(turn.run.question);
  }
  const nextSteps: NextSteps = { locked, mode: composer.mode, aiReady, attached: composer.objects.length,
    onSwitchToEvidence: () => { composer.setMode("evidence_search"); focusComposer("textarea"); },
    onTryAskAI: () => { if (aiReady) { composer.setMode("personal"); focusComposer("textarea"); } },
    onRemoveObjects: () => { composer.setObjects([]); focusComposer("textarea"); },
    onOpenStatus: state.openStatus,
    onChangeContext: () => focusComposer(composer.objects.length > 0 ? ".assistant-context-tray" : "textarea") };

  const runOf = (runId: string) => turns.find(turn => turn.run.id === runId)?.run;
  const descriptor = sources.tabs.find(tab => sourceTabKey(tab) === sources.activeKey);
  let content: SourceContent = { kind: "unavailable" };
  if (descriptor?.kind === "object") content = { kind: "object", objectId: descriptor.objectId };
  if (descriptor?.kind === "trace" && chat.detail) {
    const turn = turns.find(item => item.id === descriptor.turnId && item.run.id === descriptor.runId);
    if (turn) content = { kind: "trace", target: { scope: { conversationId: chat.detail.conversation.id, turnId: turn.id,
      runId: turn.run.id }, sequence: descriptor.sequence } };
  }
  if (descriptor?.kind === "reference") {
    const run = runOf(descriptor.runId);
    const reference = run ? references(run)[descriptor.referenceIndex] : undefined;
    if (reference) content = { kind: "reference", reference };
  }
  if (descriptor?.kind === "evidence-step") {
    const run = runOf(descriptor.runId);
    const step = run?.steps[descriptor.index];
    if (run && step) content = { kind: "evidence-step", step, references: references(run) };
  }
  const tabLabel = (tab: SourceDescriptor) => tab.kind === "reference"
    ? `Source ${citationNumber(runOf(tab.runId), tab.referenceIndex)} · ${tab.runId.slice(-8)}`
    : tab.kind === "trace" ? `Trace · ${tab.sequence === null ? "turn" : `step ${tab.sequence}`}`
      : tab.kind === "evidence-step" ? `Search · step ${tab.index + 1}` : `Object · ${tab.objectId}`;
  const title = chat.detail?.conversation.title || chat.conversations.find(row => row.id === chat.selectedId)?.title
    || "New conversation";
  const graphId = composer.objects[0]?.id;
  const help = state.processing ? "An investigation is in progress. Wait for it to finish or cancel it before sending another question."
    : state.limited ? "100-turn limit reached. Start a new conversation to continue." : "";

  return (
    <AssistantLayers ref={root} aria-label="Co-pilot conversation" className="relative flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 items-center gap-2 border-b border-border px-3 py-2">
        <h3 className="min-w-0 flex-1 truncate text-sm font-medium" title={title}>{title}</h3>
        {sources.tabs.length > 0 && <button ref={sourceTrigger} type="button" className={buttonVariants({ variant: "outline", size: "xs" })}
          aria-label="Open source tabs" aria-expanded={sources.open && !overlay.open}
          onClick={() => { overlay.setOpen(false); sources.show(); }}>Sources ({sources.tabs.length})</button>}
        <AIStatusPill visible={state.visible} onStatus={state.setPersonal} openRequest={state.statusRequest} />
      </div>
      {sources.storageError && <p role="status" className="shrink-0 px-3 py-1 text-xs text-muted-foreground">{sources.storageError}</p>}
      <CoPilotTranscript nextSteps={nextSteps} reasonId={reasonId} helpNoticeId={helpNoticeId} onRunStep={runStep}
        onReference={openReference} onSource={addSource} onEdit={editTurn} composerInput={composerInput} />
      <QuickAskRow items={suggestions} askBlocked={state.blocked} onSelect={item => runStep(item)} />
      <CoPilotComposer question={composer.question} mode={composer.mode} locked={locked} sending={chat.busy} canSend={canSend}
        aiReady={aiReady} aiReason={`Organisation AI · ${organisationState(personal)}. Evidence search works now.`}
        reasonId={reasonId} helpNoticeId={helpNoticeId} editing={composer.editing?.sequence ?? null}
        onCancelEdit={() => composer.setEditing(null)} objects={composer.objects}
        onQuestion={composer.setQuestion} onMode={composer.setMode}
        onObject={object => composer.setObjects(composer.objects.length < 5 && !composer.objects.some(item => item.id === object.id)
          ? [...composer.objects, object] : composer.objects)}
        onRemoveObject={id => composer.setObjects(composer.objects.filter(object => object.id !== id))}
        onPreviewObject={objectId => addSource({ kind: "object", objectId })}
        onSend={() => void state.submit()} help={help}
        commands={{ canCreate: !locked && !chat.loading, aiReady, graphAvailable: Boolean(graphId),
          newConversation: state.newConversation, setMode: composer.setMode,
          showGraph: () => { if (graphId) runStep({ label: "Show in graph", action: "open_graph", params: { object_ids: [graphId] } }); } }} />
      {overlay.open && state.visible && <ConversationsOverlay conversations={chat.conversations} selectedId={chat.selectedId}
        busy={chat.busy || chat.loading} focusSearch={overlay.focusSearch} trigger={overlay.trigger}
        onRefresh={() => void chat.session.refreshList()} onClose={() => overlay.setOpen(false)}
        onSelect={state.selectConversation} />}
      <SourcePane tabs={sources.tabs.map(tab => ({ key: sourceTabKey(tab), label: tabLabel(tab) }))} activeKey={sources.activeKey}
        content={content} visible={state.visible && sources.open && !overlay.open} conversationId={chat.detail?.conversation.id}
        onSelect={sources.select} onCloseTab={sources.close} onHide={hideSources} onRunStep={input => runStep(input)}
        onReference={reference => {
          const run = descriptor && "runId" in descriptor ? runOf(descriptor.runId) : undefined;
          if (run) openReference(run, reference);
        }}
        onSummary={(summaryId, runId) => {
          sources.hide();
          const query = new URLSearchParams({ summary: summaryId, run: runId });
          void navigate(`${href("insights", { tab: "summaries" })}&${query.toString()}`);
        }} />
    </AssistantLayers>
  );
}
