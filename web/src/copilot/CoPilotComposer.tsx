import {useEffect, useId, useRef, useState} from "react";
import {flushSync} from "react-dom";
import {ArrowUp} from "lucide-react";
import {useAssistantLayer} from "../assistant/AssistantLayers";
import {command, type CommandContext, type ComposerMode} from "../assistant/commands";
import {ContextMentions} from "../assistant/ContextMentions";
import {contextRenderer} from "../assistant/registry";
import {privacyNotice} from "../settings/aiStatusText";
import {Button, buttonVariants} from "../ui/button";

export type ComposerObject = {readonly id: string; readonly name: string};
type Props = {
  readonly question: string; readonly mode: ComposerMode;
  readonly locked: boolean; readonly sending: boolean; readonly canSend: boolean; readonly aiReady: boolean;
  readonly aiReason: string; readonly help: string; readonly reasonId: string; readonly helpNoticeId: string;
  readonly editing: number | null; readonly onCancelEdit: () => void;
  readonly objects: readonly ComposerObject[]; readonly commands: CommandContext;
  readonly onQuestion: (value: string) => void; readonly onMode: (value: ComposerMode) => void;
  readonly onObject: (value: ComposerObject) => void; readonly onRemoveObject: (id: string) => void;
  readonly onSend: () => void; readonly onPreviewObject: (id: string) => void;
};

const MODE_BUTTON = "inline-flex h-7 items-center gap-1.5 rounded-md px-2.5 text-xs font-medium text-muted-foreground "
  + "hover:text-foreground aria-pressed:bg-background aria-pressed:text-foreground aria-pressed:shadow-sm disabled:opacity-50";

export function CoPilotComposer(props: Props) {
  const questionId = useId(), helpId = useId(), menuId = useId(), listboxId = useId();
  const input = useRef<HTMLTextAreaElement>(null), menu = useRef<HTMLDivElement>(null);
  const [dismissed, setDismissed] = useState<string | null>(null);
  const [active, setActive] = useState<{readonly key: string; readonly id: string} | null>(null);
  const [privacy, setPrivacy] = useState(false);
  // A /command is one word. An @ query may span words; it ends at a newline, another @, any of ,.;:!? or 40 characters.
  const match = /(?:^|\s)(\/)([^\s@/]*)$/.exec(props.question) ?? /(?:^|\s)(@)([^\n@,.;:!?]{0,40})$/.exec(props.question);
  const query = match?.[2] ?? "";
  // A dismissed @ menu stays closed while text is added to its query; any edit reopens a / menu.
  const closed = dismissed !== null && (match?.[1] === "@"
    ? props.question.length - query.length <= dismissed.length && props.question.startsWith(dismissed) : dismissed === props.question);
  const trigger = match && !closed ? match[1] : null;
  const choices = [...command].filter(([name]) => name.startsWith(query.toLowerCase()));
  const open = Boolean(trigger) && !props.locked && (trigger === "@" || choices.length > 0);
  const listbox = open && trigger === "@";
  const activeKey = JSON.stringify([props.question, props.objects.map(object => object.id)]);
  const activeId = listbox && active?.key === activeKey ? active.id : undefined;
  useEffect(() => {if (!listbox) setActive(null);}, [listbox]);
  const raiseMenu = useAssistantLayer("menu", open ? () => {setDismissed(props.question); input.current?.focus();} : undefined);
  function consume() {
    if (match) props.onQuestion(props.question.slice(0, props.question.length - query.length - 1));
    setDismissed(null); input.current?.focus();
  }
  function preview(id: string) {
    // The source pane takes focus and the top Escape layer as it opens; give both back to the listbox that previewed it.
    flushSync(() => props.onPreviewObject(id));
    raiseMenu(); input.current?.focus();
  }
  const ObjectsContext = contextRenderer("harbor/assistant-core");
  return <form className="chat-composer flex shrink-0 flex-col gap-2 border-t border-border bg-card px-3 py-3 text-sm"
    onSubmit={event => {event.preventDefault(); if (props.canSend) props.onSend();}}>
    {props.editing !== null && <p className="flex items-center gap-2 text-xs text-muted-foreground"><span>Editing turn {props.editing}</span> ·
      <button type="button" className={buttonVariants({variant: "outline", size: "xs"})} aria-label="Cancel editing" disabled={props.locked}
        onClick={() => {props.onCancelEdit(); input.current?.focus();}}>Cancel</button></p>}
    <div className="flex flex-wrap items-center gap-2">
      <div className="inline-flex rounded-lg bg-muted p-0.5" role="group" aria-label="Investigation mode">
        <button type="button" className={MODE_BUTTON} aria-pressed={props.mode === "evidence_search"} disabled={props.locked}
          onClick={() => props.onMode("evidence_search")}>Search evidence</button>
        <button type="button" className={MODE_BUTTON} aria-pressed={props.mode === "personal"} disabled={props.locked || !props.aiReady}
          aria-describedby={props.aiReady ? undefined : props.reasonId} title={props.aiReady ? "Ask the organisation’s AI" : props.aiReason}
          onClick={() => props.onMode("personal")}><span className={`size-1.5 rounded-full ${props.aiReady ? "bg-primary" : "bg-amber-500"}`}
            aria-hidden="true" />Ask AI</button>
      </div>
      {!props.aiReady && <p id={props.reasonId} className="text-xs text-muted-foreground">{props.aiReason}</p>}
    </div>
    <div className="assistant-context-tray flex flex-wrap gap-1.5 empty:hidden" role="group" aria-label="Question context" tabIndex={-1}>
      {props.objects.length > 0 && <ObjectsContext objects={props.objects} disabled={props.locked} onRemoveObject={props.onRemoveObject}/>}
    </div>
    {props.objects.length >= 5 && <p className="text-xs text-muted-foreground">Five objects attached. Remove one to add another.</p>}
    <label htmlFor={questionId} className="sr-only">Ask the co-pilot</label>
    <div className="relative">
      <textarea ref={input} id={questionId} value={props.question} onChange={event => {
        const value = event.target.value;
        setDismissed(current => closed && current !== null && value.startsWith(current) ? current : null); props.onQuestion(value);
      }}
        className="block max-h-60 min-h-16 w-full resize-none rounded-md border border-input bg-background px-3 py-2 pr-12 text-sm text-foreground placeholder:text-muted-foreground focus-visible:outline-2 focus-visible:outline-ring disabled:opacity-50"
        placeholder="Ask a question · @ entities · / commands" disabled={props.locked} required minLength={3} maxLength={2000} rows={2}
        aria-describedby={helpId} aria-autocomplete="list" aria-haspopup="listbox"
        aria-controls={open ? (listbox ? listboxId : menuId) : undefined} aria-activedescendant={activeId}
        onKeyDown={event => {
          if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
          const options = listbox ? [...menu.current?.querySelectorAll<HTMLElement>('[role="option"]:not([aria-disabled="true"])') ?? []] : [];
          const index = options.findIndex(option => option.id === activeId), current = options[index];
          const first = trigger === "/" ? menu.current?.querySelector<HTMLButtonElement>("button:not(:disabled)") : options[0];
          // An @ menu with nothing to choose yet (loading, or every match disabled) leaves Enter to send the
          // literal text; a typed /command is never sent as a question.
          const menuTakesEnter = open && (trigger === "/" || Boolean(first));
          const next = event.key === "ArrowDown" ? options[index + 1] ?? current : event.key === "ArrowUp" && current ? options[index - 1] ?? current : undefined;
          if (next) {event.preventDefault(); setActive({key: activeKey, id: next.id}); next.scrollIntoView({block: "nearest"});}
          else if (open && event.key === "ArrowDown") {event.preventDefault(); if (trigger === "/") first?.focus();}
          else if (current && event.key === "Enter" && event.shiftKey) {
            event.preventDefault();
            const objectId = current.dataset.objectId;
            if (objectId) preview(objectId);
          }
          else if (current && event.key === "Tab" && !event.shiftKey) {event.preventDefault(); current.click();}
          else if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            if (menuTakesEnter) (current ?? first)?.click(); else if (props.canSend) props.onSend();
          }
        }} />
      <Button type="submit" size="icon-sm" className="absolute right-2 bottom-2" disabled={!props.canSend} aria-label="Send question"
        title={props.sending ? "Working…" : "Send"}><ArrowUp aria-hidden="true" /></Button>
    </div>
    {open && <div ref={menu} id={menuId} role={listbox ? undefined : "region"} aria-label={listbox ? undefined : "Assistant commands"}
      className="max-h-64 overflow-y-auto rounded-md border border-border bg-popover text-popover-foreground shadow-md">
      {listbox ? <ContextMentions id={listboxId} activeId={activeId} query={query.trim()}
        selectedIds={props.objects.map(object => object.id)} disabled={props.locked} onEmpty={() => setDismissed(props.question)} onPreview={preview}
        onObject={object => {props.onObject(object); consume();}} /> : <div className="flex flex-col p-1">
        {choices.map(([name, entry]) => <button type="button" key={name} disabled={!entry.available(props.commands)}
          className="rounded px-2 py-1.5 text-left text-sm hover:bg-muted disabled:opacity-50"
          onClick={() => {consume(); entry.run(props.commands);}}>/{name} · {entry.label}</button>)}
      </div>}
    </div>}
    <p className="text-xs text-muted-foreground">Enter to send · Shift+Enter for a new line</p>
    {props.help && <p id={props.helpNoticeId} className="text-xs text-amber-300" role="status">{props.help}</p>}
    {props.mode === "personal" ? <><p className="text-xs text-muted-foreground" id={helpId}><span>Sent to OpenAI via the organisation’s ChatGPT, storage off</span> · <button type="button"
      className="underline underline-offset-2 hover:text-foreground" aria-label="Privacy details" aria-expanded={privacy}
      onClick={() => setPrivacy(value => !value)}>details</button></p>
      {privacy && <p className="text-xs text-muted-foreground">{privacyNotice}</p>}</> : <p className="text-xs text-muted-foreground" id={helpId}>No AI · stays in Ontograph</p>}
  </form>;
}
