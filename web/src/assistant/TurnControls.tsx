import { useEffect, useId, useRef, useState, type JSX } from "react";
import { errorMessage } from "../api/client";
import { buttonVariants } from "../ui/button";
import { useAssistantLayer } from "./AssistantLayers";
import type { Run } from "./runContracts";

const outline = buttonVariants({ variant: "outline", size: "sm" });

// Edit question and Run again start a new turn, so they wait while another turn runs or the conversation is full.
export type TurnRerun = {
  readonly blocked: boolean;
  readonly describedBy?: string | undefined;
  readonly onEdit: () => void;
  readonly onRerun: () => Promise<void>;
};
export type TurnControlsProps = {
  readonly run: Run;
  readonly editable: boolean;
  readonly historyOnly: boolean;
  readonly busy: boolean;
  readonly aiReady: boolean;
  readonly onCancel: () => Promise<void>;
  readonly rerun?: TurnRerun | undefined;
};
export type TurnElapsedProps = { readonly run: Run; readonly historyOnly?: boolean };

function duration(seconds: number): string {
  return `${Math.floor(seconds / 60)}m ${String(seconds % 60).padStart(2, "0")}s`;
}

function isActive(status: Run["status"]): boolean {
  switch (status) {
    case "queued": case "running": return true;
    case "completed": case "failed": case "cancelled": return false;
    default: { const exhaustive: never = status; return exhaustive; }
  }
}

export function TurnElapsed(props: TurnElapsedProps): JSX.Element {
  return <ElapsedClock key={JSON.stringify([props.run.id, props.run.created_at, props.run.status, props.historyOnly])} {...props} />;
}

function ElapsedClock({ run, historyOnly = false }: TurnElapsedProps): JSX.Element {
  const [now, setNow] = useState(Date.now);
  const started = Date.parse(run.created_at);
  const ticking = !historyOnly && isActive(run.status) && Number.isFinite(started);
  useEffect(() => {
    if (!ticking) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [ticking]);
  const elapsed = ticking && now >= started ? duration(Math.floor((now - started) / 1000)) : "Not recorded";
  const budget = run.reasoning ? duration(run.reasoning.time_budget_seconds) : "Not recorded";
  return <p className="text-xs text-muted-foreground tabular-nums [overflow-wrap:anywhere]" role="timer" aria-live="off">Elapsed: {elapsed} · Time budget: {budget}</p>;
}

export function TurnControls(props: TurnControlsProps): JSX.Element {
  return <ControlsForRun key={JSON.stringify([props.run.id, props.run.mode])} {...props} />;
}

function ControlsForRun({ run, editable, historyOnly, busy, aiReady, onCancel, rerun }: TurnControlsProps): JSX.Element {
  const [confirming, setConfirming] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const inFlight = useRef(false);
  const mounted = useRef(true);
  const trigger = useRef<HTMLButtonElement>(null);
  const confirmationId = useId();
  const active = isActive(run.status);
  const allowed = editable && !historyOnly && !busy;
  const canRerun = allowed && !pending && !rerun?.blocked && (run.mode === "evidence_search" || aiReady);
  const showConfirmation = confirming && active && allowed;
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => { if (!active || !allowed) setConfirming(false); }, [active, allowed]);
  function dismiss(): void { setConfirming(false); trigger.current?.focus(); }
  useAssistantLayer("menu", showConfirmation ? dismiss : undefined);
  async function perform(action: () => Promise<void>): Promise<void> {
    if (!allowed || inFlight.current) return;
    inFlight.current = true; setPending(true); setError(""); setConfirming(false);
    try { await action(); }
    catch (cause: unknown) {
      const message = await errorMessage(cause);
      if (mounted.current) setError(message);
    } finally {
      inFlight.current = false;
      if (mounted.current) setPending(false);
    }
  }
  return <div className="flex min-w-0 flex-col items-start gap-2" onKeyDown={event => {
    if (showConfirmation && event.key === "Escape" && !event.nativeEvent.isComposing && event.nativeEvent.keyCode !== 229) {
      event.preventDefault(); event.stopPropagation(); dismiss();
    }
  }}>
    {active && !historyOnly && <button ref={trigger} type="button" className={outline} disabled={!allowed || pending}
      aria-expanded={showConfirmation} aria-controls={showConfirmation ? confirmationId : undefined}
      onClick={() => { if (allowed && !inFlight.current) { if (run.mode === "personal") setConfirming(true); else void perform(onCancel); } }}>
      {pending ? "Cancelling…" : "Cancel investigation"}
    </button>}
    {showConfirmation && <div id={confirmationId} className="flex flex-col gap-2 rounded-lg border border-border p-3 text-sm" role="group" aria-label="Stop investigation confirmation">
      <p>Stop this investigation? Work so far is discarded.</p>
      <div className="flex flex-wrap gap-2">
        <button type="button" className={outline} autoFocus onClick={dismiss}>Keep investigating</button>
        <button type="button" className={outline} disabled={pending} onClick={() => void perform(onCancel)}>Stop investigation</button>
      </div>
    </div>}
    {!active && editable && !historyOnly && rerun && <div className="flex flex-wrap gap-2">
      <button type="button" className={outline} disabled={!canRerun} aria-describedby={canRerun ? undefined : rerun.describedBy}
        onClick={() => { if (canRerun) rerun.onEdit(); }}>Edit question</button>
      <button type="button" className={outline} disabled={!canRerun} aria-describedby={canRerun ? undefined : rerun.describedBy}
        onClick={() => { if (canRerun) void perform(rerun.onRerun); }}>{pending ? "Running again…" : "Run again"}</button>
    </div>}
    {error && <p className="m-0 rounded-md border border-current p-2 text-sm whitespace-pre-wrap text-destructive [overflow-wrap:anywhere]" role="alert">{error}</p>}
  </div>;
}
