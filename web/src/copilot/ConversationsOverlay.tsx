import { useEffect, useRef, useState } from "react";
import type { RefObject } from "react";
import { X } from "lucide-react";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import type { Conversation } from "../assistant/chatContracts";
import { useAssistantLayer } from "../assistant/AssistantLayers";
import { Button } from "../ui/button";
import { groupConversations } from "./conversationGroups";
import { searchConversations } from "./conversationSearch";
import type { ConversationMatch } from "./conversationSearch";

export const CONVERSATIONS_ID = "copilot-conversations";
const SEARCH_DELAY_MS = 250;

type Props = {
  readonly conversations: readonly Conversation[];
  readonly selectedId: string;
  readonly busy: boolean;
  readonly focusSearch: number;
  readonly trigger: RefObject<HTMLButtonElement | null>;
  readonly onRefresh: () => void;
  readonly onClose: () => void;
  readonly onSelect: (id: string) => void;
};

type Search = { readonly q: string; readonly status: "loading" | "ready" | "error";
  readonly rows: readonly ConversationMatch[]; readonly error: string };

function updatedDate(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Date not recorded" : date.toLocaleDateString(undefined, { dateStyle: "short" });
}

const asMatch = (conversation: Conversation): ConversationMatch =>
  ({ conversation, snippet: "", matched_field: "title", turn_id: null, status: null });

export function ConversationsOverlay(props: Props) {
  const api = useApi();
  const [query, setQuery] = useState("");
  const q = query.trim();
  const [search, setSearch] = useState<Search | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const latest = useRef(props);
  latest.current = props;
  useAssistantLayer("sidebar", props.onClose);

  useEffect(() => {
    latest.current.onRefresh();
    return () => { latest.current.trigger.current?.focus({ preventScroll: true }); };
  }, []);
  useEffect(() => {
    const frame = requestAnimationFrame(() => input.current?.focus());
    return () => cancelAnimationFrame(frame);
  }, [props.focusSearch]);
  useEffect(() => {
    if (!q) { setSearch(null); return; }
    const controller = new AbortController();
    setSearch(current => ({ q, status: "loading", rows: current?.rows ?? [], error: "" }));
    const timer = setTimeout(() => {
      searchConversations(api, q, controller.signal)
        .then(rows => { if (!controller.signal.aborted) setSearch({ q, status: "ready", rows, error: "" }); })
        .catch(async (cause: unknown) => {
          const message = await errorMessage(cause);
          if (!controller.signal.aborted) setSearch({ q, status: "error", rows: [], error: message });
        });
    }, SEARCH_DELAY_MS);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [api, q]);

  const searching = q !== "";
  const rows = searching ? search?.rows ?? [] : props.conversations.map(asMatch);
  const groups = groupConversations(rows, new Date());
  const loading = searching && search?.status === "loading";
  return (
    <section id={CONVERSATIONS_ID} aria-label="Conversations"
      className="absolute inset-0 z-30 flex min-h-0 flex-col bg-card text-card-foreground"
      onKeyDown={event => {
        if (event.key !== "Tab" || event.defaultPrevented || event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
        const focused = document.activeElement;
        if (!event.currentTarget.contains(focused)) return;
        const controls = [...event.currentTarget.querySelectorAll<HTMLElement>("button:not(:disabled), input:not(:disabled), [tabindex]")]
          .filter(control => control.tabIndex >= 0 && control.getClientRects().length > 0);
        const first = controls[0], last = controls.at(-1);
        if (event.shiftKey && focused === first) { event.preventDefault(); last?.focus(); }
        else if (!event.shiftKey && focused === last) { event.preventDefault(); first?.focus(); }
      }}>
      <header className="flex shrink-0 flex-col gap-2 border-b border-border px-3 py-3">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-sm font-semibold">Conversations</h3>
          <Button variant="ghost" size="icon-sm" aria-label="Close conversations" onClick={props.onClose}>
            <X aria-hidden="true" />
          </Button>
        </div>
        <label className="flex flex-col gap-1 text-xs text-muted-foreground">Search conversations
          <input ref={input} type="search" value={query} maxLength={200} placeholder="Titles, questions and answers"
            onChange={event => setQuery(event.target.value)}
            className="h-8 rounded-md border border-input bg-background px-2.5 text-sm text-foreground placeholder:text-muted-foreground focus-visible:outline-2 focus-visible:outline-ring" />
        </label>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto px-2 py-2" aria-busy={loading}>
        {loading && <p role="status" className="px-1 py-2 text-xs text-muted-foreground">Searching your conversations…</p>}
        {search?.status === "error" && <p role="alert" className="px-1 py-2 text-sm text-destructive">{search.error}</p>}
        {!loading && search?.status !== "error" && rows.length === 0 &&
          <p className="px-1 py-2 text-sm text-muted-foreground">{searching ? "No matching conversations." : "No conversations yet."}</p>}
        {groups.map(group => (
          <section key={group.group} className="flex flex-col gap-0.5 pb-3">
            <h4 className="px-1 pb-1 text-xs font-semibold text-muted-foreground">{group.group}</h4>
            <ul className="m-0 flex list-none flex-col gap-0.5 p-0">
              {group.rows.map(match => {
                const conversation = match.conversation, title = conversation.title || "New conversation";
                const current = props.selectedId === conversation.id;
                const status = !searching ? null : match.status === "running" || match.status === "queued" ? "Running"
                  : match.status === "failed" ? "Failed" : null;
                return (
                  <li key={conversation.id}>
                    <button type="button" aria-label={`Open conversation ${title}`} aria-current={current ? "true" : undefined}
                      disabled={props.busy} onClick={() => props.onSelect(conversation.id)}
                      className="flex w-full flex-col gap-0.5 rounded-md px-2 py-1.5 text-left hover:bg-muted aria-[current=true]:bg-muted disabled:opacity-50">
                      <span className="truncate text-sm font-medium">{title}</span>
                      <span className="flex items-center gap-2 text-xs text-muted-foreground">
                        <time dateTime={conversation.updated_at}>{updatedDate(conversation.updated_at)}</time>
                        {status && <span className={status === "Failed" ? "text-destructive" : "text-primary"}>{status}</span>}
                      </span>
                      {searching && match.matched_field !== "title" && match.snippet &&
                        <span className="line-clamp-2 text-xs text-muted-foreground">{match.snippet}</span>}
                    </button>
                  </li>
                );
              })}
            </ul>
          </section>
        ))}
      </div>
    </section>
  );
}
