import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import type { RefObject } from "react";
import { useLocation } from "react-router";
import type { AnalyticalContext } from "../assistant/analyticalContracts";
import type { ComposerMode } from "../assistant/commands";
import type { ChatTurn, TurnPayload } from "../assistant/chatContracts";
import { isHiddenTurn } from "../assistant/chatContracts";
import type { PersonalStatus } from "../personalAI";
import type { ProposalDraft } from "../proposals/proposalDraft";
import type { ComposerObject } from "./CoPilotComposer";
import { useStepRunner } from "./stepRunner";
import type { StepRunner } from "./stepRunner";
import { useConversations } from "./useConversations";
import { useCurrentView } from "./viewContext";
import { VIEW_LIMITS } from "./viewContextContract";
import type { ViewContext } from "./viewContextContract";

export const VIEW_SETTLE_MS = 2000;

const viewRoute = (route: string) => Array.from(route).slice(0, VIEW_LIMITS.route).join("");

type Editing = { readonly turnId: string; readonly sequence: number; readonly analyticalContext: AnalyticalContext | null };

export type CoPilotState = {
  readonly visible: boolean;
  readonly chat: ReturnType<typeof useConversations>;
  readonly overlay: { readonly open: boolean; readonly focusSearch: number; readonly setOpen: (open: boolean) => void;
    readonly trigger: RefObject<HTMLButtonElement | null> };
  readonly composer: {
    readonly question: string; readonly setQuestion: (question: string) => void;
    readonly mode: ComposerMode; readonly setMode: (mode: ComposerMode) => void;
    readonly objects: readonly ComposerObject[]; readonly setObjects: (objects: readonly ComposerObject[]) => void;
    readonly editing: Editing | null; readonly setEditing: (editing: Editing | null) => void;
  };
  readonly personal: PersonalStatus | null;
  readonly setPersonal: (status: PersonalStatus | null) => void;
  readonly statusRequest: number;
  readonly openStatus: () => void;
  readonly processing: boolean;
  readonly limited: boolean;
  readonly blocked: boolean;
  readonly sent: number;
  readonly finished: { readonly turnId: string; readonly count: number } | null;
  readonly onFinish: (turn: ChatTurn) => void;
  readonly send: (payload: TurnPayload, slot?: "composer" | "resend") => Promise<boolean>;
  readonly submit: () => Promise<void>;
  readonly ask: (question: string) => Promise<boolean>;
  readonly proposal: ProposalDraft | null;
  readonly propose: (draft: ProposalDraft) => void;
  readonly closeProposal: () => void;
  readonly runStep: StepRunner;
  readonly newConversation: () => void;
  readonly selectConversation: (id: string) => void;
};

export const CoPilotContext = createContext<CoPilotState | null>(null);

export function useCoPilot(): CoPilotState {
  const state = useContext(CoPilotContext);
  if (!state) throw new Error("useCoPilot needs CoPilotProvider");
  return state;
}

export function composerPayload(composer: CoPilotState["composer"]): TurnPayload {
  return { question: composer.question, mode: composer.mode, selected_ids: composer.objects.map(object => object.id),
    analytical_context: composer.editing?.analyticalContext ?? null,
    ...(composer.editing ? { source_turn_id: composer.editing.turnId, source_relation: "edit" as const } : {}) };
}

export function useCoPilotState(visible: boolean, searchRequest: number): CoPilotState {
  const chat = useConversations(visible);
  const view = useCurrentView();
  const viewRef = useRef(view);
  viewRef.current = view;
  const location = useLocation();
  const route = viewRoute(location.pathname + location.search);
  const viewWaiters = useRef(new Set<() => void>());
  useEffect(() => { for (const wake of [...viewWaiters.current]) wake(); }, [view, route]);
  // A send carries the view of the screen on show; right after a move it waits for that screen's view to settle.
  // The screen on show is the URL: a move changes it at once, but `location` only once React renders the move.
  const shownView = useCallback(() => new Promise<ViewContext | null>(resolve => {
    const shown = () => viewRef.current?.route === viewRoute(window.location.pathname + window.location.search)
      ? viewRef.current : null;
    const now = shown();
    if (now) { resolve(now); return; }
    const check = () => { const next = shown(); if (next) finish(next); };
    const timer = setTimeout(() => finish(null), VIEW_SETTLE_MS);
    function finish(result: ViewContext | null) {
      clearTimeout(timer);
      viewWaiters.current.delete(check);
      resolve(result);
    }
    viewWaiters.current.add(check);
  }), []);
  const waitingForView = useRef(false);
  const [overlayOpen, setOverlayOpen] = useState(false);
  const [focusSearch, setFocusSearch] = useState(0);
  const trigger = useRef<HTMLButtonElement>(null);
  const [question, setQuestion] = useState("");
  const [mode, setMode] = useState<ComposerMode>("evidence_search");
  const [objects, setObjects] = useState<readonly ComposerObject[]>([]);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [personal, setPersonal] = useState<PersonalStatus | null>(null);
  const [statusRequest, setStatusRequest] = useState(0);
  const [sent, setSent] = useState(0);
  const [finished, setFinished] = useState<CoPilotState["finished"]>(null);
  const onFinish = useCallback((turn: ChatTurn) => {
    setFinished(current => ({ turnId: turn.id, count: (current?.count ?? 0) + 1 }));
  }, []);
  const [proposal, setProposal] = useState<ProposalDraft | null>(null);
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  // Only a status that says AI is not ready changes the mode; an unknown status keeps the user's choice.
  const notReady = personal !== null && !personal.ready;
  useEffect(() => { if (notReady) setMode("evidence_search"); }, [notReady]);
  useEffect(() => { if (!visible) setOverlayOpen(false); }, [visible]);
  const appliedSearch = useRef(searchRequest);
  useEffect(() => {
    if (searchRequest <= appliedSearch.current) return;
    appliedSearch.current = searchRequest;
    setOverlayOpen(true);
    setFocusSearch(count => count + 1);
  }, [searchRequest]);

  const turns = chat.detail?.turns ?? [];
  const processing = turns.some(turn => !isHiddenTurn(turn) && (turn.run.status === "queued" || turn.run.status === "running"));
  // Hidden turns count toward the server's 100-turn limit too.
  const limited = Math.max(turns.length, chat.detail?.last_sequence ?? 0) >= 100;
  const blocked = chat.busy || processing || limited;

  const session = chat.session;
  const send = useCallback(async (payload: TurnPayload, slot: "composer" | "resend" = "composer") => {
    if (waitingForView.current) return false;
    waitingForView.current = true;
    let current: ViewContext | null;
    try { current = await shownView(); } finally { waitingForView.current = false; }
    if (!mounted.current) return false;
    const sentNow = await session.send(current ? { ...payload, view: current } : payload, slot);
    if (sentNow && mounted.current) setSent(count => count + 1);
    return sentNow;
  }, [session, shownView]);

  const composer = useMemo(() => ({ question, setQuestion, mode, setMode, objects, setObjects, editing, setEditing }),
    [question, mode, objects, editing]);
  useEffect(() => { session.resetPayload(composerPayload(composer)); }, [session, composer]);

  const submit = useCallback(async () => {
    const payload = composerPayload(composer);
    if (blocked || chat.loading || payload.question.trim().length < 3) return;
    if (payload.mode === "personal" && !personal?.ready) return;
    const done = await send(payload);
    if (done && mounted.current) {
      setQuestion(text => text === payload.question ? "" : text);
      setEditing(null);
    }
  }, [composer, blocked, chat.loading, personal, send]);

  const ask = useCallback(async (text: string) => {
    if (blocked || chat.loading) return false;
    const chosen: ComposerMode = mode === "personal" && personal?.ready ? "personal" : "evidence_search";
    return send({ question: text, mode: chosen, selected_ids: [], analytical_context: null }, "resend");
  }, [blocked, chat.loading, mode, personal, send]);

  const propose = useCallback((draft: ProposalDraft) => { setProposal(draft); }, []);
  const closeProposal = useCallback(() => { setProposal(null); }, []);
  const runStep = useStepRunner({ ask, propose });

  const clearComposer = useCallback(() => { setQuestion(""); setObjects([]); setEditing(null); }, []);
  const newConversation = useCallback(() => {
    if (chat.busy || chat.loading) return;
    setOverlayOpen(false);
    clearComposer();
    session.startNew();
  }, [chat.busy, chat.loading, clearComposer, session]);
  const selectConversation = useCallback((id: string) => {
    setOverlayOpen(false);
    if (id === chat.selectedId) return;
    clearComposer();
    void session.select(id);
  }, [chat.selectedId, clearComposer, session]);
  const openStatus = useCallback(() => setStatusRequest(count => count + 1), []);

  return {
    visible, chat, overlay: { open: overlayOpen, focusSearch, setOpen: setOverlayOpen, trigger }, composer, personal, setPersonal,
    statusRequest, openStatus, processing, limited, blocked, sent, finished, onFinish, send, submit, ask, proposal, propose, closeProposal,
    runStep, newConversation, selectConversation,
  };
}
