import {useEffect, useId, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore} from "react";
import {createPortal} from "react-dom";
import {X} from "lucide-react";
import {Link} from "react-router";
import {useSession} from "../api/session";
import {PersonalAISession, organisationState} from "../personalAI";
import type {PersonalStatus} from "../personalAI";
import {href} from "../router/routes";
import {allowanceText, memberMessage} from "../settings/aiStatusText";
import {useAITransportAllowed} from "../settings/aiTransport";
import {buttonVariants} from "../ui/button";
import {useAssistantLayer} from "./AssistantLayers";

type Props = {
  readonly visible: boolean;
  readonly onStatus: (status: PersonalStatus | null) => void;
  readonly onManage?: (() => void) | undefined;
  readonly openRequest?: number | undefined;
};

export function AIStatusPill(props: Props) {
  const {token, session} = useSession();
  return <StatusPill key={token} token={token} aiAdmin={session.ai_admin} {...props} />;
}

function StatusPill(props: Props & {readonly token: string; readonly aiAdmin: boolean}) {
  const local = useAITransportAllowed();
  const [foreground, setForeground] = useState(() => typeof document === "undefined" || !document.hidden);
  const active = local && props.visible && foreground;
  const session = useMemo(() => new PersonalAISession(props.token), [props.token]);
  const state = useSyncExternalStore(session.subscribe, session.snapshot, session.snapshot);
  const status = state.status, label = organisationState(status);
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState({left: 16, top: 16, width: 320, maxHeight: 480});
  const trigger = useRef<HTMLButtonElement>(null), popover = useRef<HTMLDivElement>(null);
  const appliedOpen = useRef(props.openRequest);
  const id = useId();
  function close() {setOpen(false); trigger.current?.focus({preventScroll: true});}
  useAssistantLayer("menu", open && props.visible && foreground ? close : undefined);
  useEffect(() => {
    const visibility = () => setForeground(!document.hidden);
    document.addEventListener("visibilitychange", visibility);
    return () => document.removeEventListener("visibilitychange", visibility);
  }, []);
  useEffect(() => {if (!props.visible || !foreground) setOpen(false);}, [props.visible, foreground]);
  useEffect(() => {
    if (appliedOpen.current === props.openRequest) return;
    appliedOpen.current = props.openRequest;
    if (props.visible && foreground) setOpen(true);
  }, [props.openRequest, props.visible, foreground]);
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const bounds = trigger.current?.getBoundingClientRect();
      if (!bounds) return;
      const width = Math.min(320, window.innerWidth - 32);
      const top = Math.max(16, Math.min(bounds.bottom + 8, window.innerHeight - 80));
      const left = Math.max(16, Math.min(bounds.right - width, window.innerWidth - width - 16));
      setPosition({left, top, width, maxHeight: window.innerHeight - top - 16});
    };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {window.removeEventListener("resize", place); window.removeEventListener("scroll", place, true);};
  }, [open, label]);
  useEffect(() => {
    if (!open) return;
    popover.current?.focus();
    const outside = (event: PointerEvent) => {
      const path = event.composedPath();
      if (!(trigger.current && path.includes(trigger.current)) && !(popover.current && path.includes(popover.current))) close();
    };
    document.addEventListener("pointerdown", outside, true);
    return () => document.removeEventListener("pointerdown", outside, true);
  }, [open]);
  useEffect(() => {if (active) void session.start(); return () => session.pause();}, [session, active]);
  useEffect(() => () => session.stop(), [session]);
  useEffect(() => {props.onStatus(local ? state.status : null);}, [state.status, props.onStatus, local]);
  return <div className="max-w-full" hidden={!props.visible}>
    <button ref={trigger} type="button" aria-expanded={open} aria-controls={open ? id : undefined} aria-haspopup="dialog"
      className="inline-flex h-7 max-w-full items-center gap-2 rounded-full border border-border bg-card px-3 text-left text-xs text-foreground hover:bg-muted focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
      onClick={() => open ? close() : setOpen(true)}>
      <span className={`size-1.5 flex-none rounded-full ${label === "Ready" ? "bg-primary" : "bg-amber-500"}`} data-ready={label === "Ready"} aria-hidden="true" />Organisation AI · {label}
    </button>
    {open && props.visible && foreground && createPortal(<div ref={popover} tabIndex={-1} id={id} role="dialog" aria-label="Organisation AI status" style={position}
      className="fixed z-50 box-border flex flex-col gap-3 overflow-y-auto overscroll-contain rounded-lg border border-border bg-popover p-4 text-sm text-popover-foreground shadow-lg [overflow-wrap:anywhere] focus-visible:outline-2 focus-visible:outline-ring">
      <div className="flex items-center justify-between gap-3"><h3 className="text-base font-semibold">Organisation AI</h3>
        <button type="button" className={buttonVariants({variant: "ghost", size: "icon-sm"})} aria-label="Close Organisation AI status" onClick={close}><X aria-hidden="true" /></button></div>
      {!local && <p className="text-amber-300">Open Ontograph at the API’s http://127.0.0.1 address on this Mac. Organisation AI requires the frontend and API to use the same origin.</p>}
      {local && !status && !state.error && <p role="status">Checking Organisation AI…</p>}
      {label === "Off in this profile" && <p className="text-amber-300">Organisation AI is turned off by this deployment’s assistant profile. Evidence search still works.</p>}
      {status && !status.enabled && label !== "Off in this profile" && <p className="text-amber-300">Organisation AI is not running. Ask your operator to start the API and worker with --personal-ai. Evidence search still works.</p>}
      {status?.enabled && <>
        <p>Organisation AI: ChatGPT, managed by your administrator.</p>
        <p role="status">{memberMessage(status)}</p>
        <p className="text-muted-foreground">Organisation allowance: {allowanceText(status)}.</p>
      </>}
      <p className="text-muted-foreground">Managed by your AI administrator.{props.aiAdmin && <> <Link to={href("organisationAI")} className="text-primary underline underline-offset-4"
        onClick={() => {close(); props.onManage?.();}}>Open Organisation AI settings</Link></>}</p>
      {state.error && <p role="alert" className="text-destructive">{state.error}</p>}
    </div>, document.body)}
  </div>;
}
