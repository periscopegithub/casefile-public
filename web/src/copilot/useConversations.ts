import { useEffect, useMemo, useSyncExternalStore } from "react";
import type { KyInstance } from "ky";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import {
  chatTurnSchema, conversationDetailSchema, conversationSchema, conversationsSchema,
  turnPayloadKey, turnRequestSchema,
  type Conversation, type ConversationDetail, type TurnPayload,
} from "../assistant/chatContracts";

export const POLL_MS = 3000;

export type ConversationSnapshot = {
  readonly conversations: readonly Conversation[];
  readonly selectedId: string;
  readonly detail: ConversationDetail | null;
  readonly loading: boolean;
  readonly busy: boolean;
  readonly error: string;
};

export class ConversationSession {
  private state: ConversationSnapshot = { conversations: [], selectedId: "", detail: null, loading: true, busy: false, error: "" };
  private readonly listeners = new Set<() => void>();
  private readonly path = "conversations";
  private controller = new AbortController();
  private active = false;
  private timer: ReturnType<typeof setInterval> | undefined;
  private polling = false;
  private fresh = false;
  private readonly retries: Record<'composer' | 'resend', {readonly key: string; readonly id: string} | null> = {composer: null, resend: null};

  constructor(private readonly client: KyInstance) {}
  readonly snapshot = () => this.state;
  readonly subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };
  private update(change: Partial<ConversationSnapshot>) {
    this.state = { ...this.state, ...change };
    this.listeners.forEach(listener => listener());
  }
  private current(signal: AbortSignal) { return this.active && !signal.aborted; }
  private begin() {
    this.controller.abort();
    this.controller = new AbortController();
    return this.controller.signal;
  }
  private async failure(error: unknown, signal: AbortSignal) {
    if (!this.current(signal)) return;
    const message = await errorMessage(error);
    if (this.current(signal)) this.update({ error: message });
  }
  private async list(signal: AbortSignal) {
    const rows = conversationsSchema.parse(await this.client.get(this.path, { signal }).json());
    if (this.current(signal)) this.update({ conversations: rows });
    return rows;
  }
  private async detail(id: string, signal: AbortSignal) {
    const detail = conversationDetailSchema.parse(await this.client.get(`${this.path}/${encodeURIComponent(id)}`, { signal }).json());
    if (this.current(signal)) this.update({ detail });
  }
  async start() {
    this.active = true;
    const signal = this.begin();
    this.update({ loading: true, busy: false, error: "" });
    clearInterval(this.timer);
    this.timer = setInterval(() => { void this.poll(); }, POLL_MS);
    try {
      const rows = await this.list(signal);
      if (!this.current(signal)) return;
      const id = this.state.selectedId || (this.fresh ? "" : rows[0]?.id ?? "");
      this.update({ selectedId: id });
      if (id) await this.detail(id, signal);
    } catch (error) { await this.failure(error, signal); }
    finally { if (this.current(signal)) this.update({ loading: false }); }
  }
  stop() {
    this.active = false;
    this.controller.abort();
    clearInterval(this.timer);
  }
  async select(id: string) {
    const signal = this.begin();
    this.fresh = false;
    this.retries.composer = null; this.retries.resend = null;
    this.update({ selectedId: id, detail: null, loading: Boolean(id), busy: false, error: "" });
    try { if (id) await this.detail(id, signal); }
    catch (error) { await this.failure(error, signal); }
    finally { if (this.current(signal)) this.update({ loading: false }); }
  }
  async poll() {
    if (!this.active || this.polling || this.state.busy || this.state.loading || !this.state.selectedId) return;
    this.polling = true;
    const signal = this.controller.signal;
    try { await this.detail(this.state.selectedId, signal); }
    catch (error) { await this.failure(error, signal); }
    finally { this.polling = false; }
  }
  resetPayload(payload: TurnPayload) {
    if (this.retries.composer && this.retries.composer.key !== turnPayloadKey(payload)) this.retries.composer = null;
  }
  private async create(title: string, signal: AbortSignal) {
    const conversation = conversationSchema.parse(await this.client.post(this.path, {
      signal, json: { title: Array.from(title).slice(0, 100).join("") },
    }).json());
    if (!this.current(signal)) return null;
    this.fresh = false;
    this.update({ selectedId: conversation.id, detail: { conversation, turns: [], last_sequence: 0 },
      conversations: [conversation, ...this.state.conversations.filter(row => row.id !== conversation.id)] });
    return conversation;
  }
  startNew() {
    this.controller.abort();
    this.controller = new AbortController();
    this.fresh = true;
    this.retries.composer = null; this.retries.resend = null;
    this.update({ selectedId: "", detail: null, loading: false, busy: false, error: "" });
  }
  async refreshList() {
    if (!this.active) return;
    const signal = this.controller.signal;
    try { await this.list(signal); }
    catch (error) { await this.failure(error, signal); }
  }
  async send(payload: TurnPayload, slot: 'composer' | 'resend' = 'composer'): Promise<boolean> {
    if (!this.active || this.state.busy || this.state.loading) return false;
    const signal = this.begin();
    this.update({ busy: true, error: "" });
    let created = false;
    try {
      const key = turnPayloadKey(payload);
      const retry = this.retries[slot];
      const request = retry?.key === key ? retry : {key, id: crypto.randomUUID()};
      this.retries[slot] = request;
      const body = turnRequestSchema.parse({ ...payload, request_id: request.id });
      let id = this.state.selectedId;
      if (!id) {
        const conversation = await this.create(body.question, signal);
        if (!conversation) return false;
        id = conversation.id;
        created = true;
      }
      const turn = chatTurnSchema.parse(await this.client.post(`${this.path}/${encodeURIComponent(id)}/turns`, { signal, json: body }).json());
      if (!this.current(signal)) return false;
      this.retries[slot] = null;
      const detail = this.state.detail;
      if (detail) this.update({ detail: { ...detail, turns: [...detail.turns.filter(row => row.id !== turn.id), turn].sort((a, b) => a.sequence - b.sequence) } });
      return true;
    } catch (error) { await this.failure(error, signal); return false; }
    finally {
      if (created && this.current(signal)) {
        try { await this.list(signal); }
        catch (error) { await this.failure(error, signal); }
      }
      if (this.current(signal)) this.update({ busy: false });
    }
  }
  async cancel(turnId: string) {
    if (!this.active || this.state.busy || !this.state.selectedId) return;
    const signal = this.begin();
    this.update({ busy: true, error: "" });
    try {
      const turn = chatTurnSchema.parse(await this.client.post(
        `${this.path}/${encodeURIComponent(this.state.selectedId)}/turns/${encodeURIComponent(turnId)}/cancel`, { signal },
      ).json());
      if (!this.current(signal)) return;
      const detail = this.state.detail;
      if (detail) this.update({ detail: { ...detail, turns: detail.turns.map(row => row.id === turn.id ? turn : row) } });
    } catch (error) { await this.failure(error, signal); }
    finally { if (this.current(signal)) this.update({ busy: false }); }
  }
}

export function useConversations(visible: boolean): ConversationSnapshot & { readonly session: ConversationSession } {
  const client = useApi();
  const session = useMemo(() => new ConversationSession(client), [client]);
  const state = useSyncExternalStore(session.subscribe, session.snapshot, session.snapshot);
  useEffect(() => {
    let active = false;
    const updateVisibility = () => {
      const next = visible && !document.hidden;
      if (next === active) return;
      active = next;
      if (active) void session.start();
      else session.stop();
    };
    document.addEventListener("visibilitychange", updateVisibility);
    updateVisibility();
    return () => {
      document.removeEventListener("visibilitychange", updateVisibility);
      session.stop();
    };
  }, [session, visible]);
  return { ...state, session };
}
