import { useEffect, useState } from "react";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { effortLabels } from "../personalReasoning";
import { buttonVariants } from "../ui/button";
import { loadAnalyticalTrace } from "./analyticalTrace";
import type { AnalyticalTrace, TraceScope } from "./analyticalTrace";

type TraceState = { readonly kind: "idle" | "loading" } | { readonly kind: "error"; readonly message: string } |
  { readonly kind: "ready"; readonly trace: AnalyticalTrace };

export function useAnalyticalTrace(scope: TraceScope, open: boolean, revision: number, outcome: string) {
  const api = useApi();
  const { conversationId, turnId, runId } = scope;
  const [state, setState] = useState<TraceState>({ kind: "idle" });
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setState({ kind: "loading" });
    void loadAnalyticalTrace(api, { conversationId, turnId, runId }, controller.signal)
      .then(trace => { if (!controller.signal.aborted) setState({ kind: "ready", trace }); })
      .catch(async (cause: unknown) => {
        const message = await errorMessage(cause);
        if (!controller.signal.aborted) setState({ kind: "error", message });
      });
    return () => controller.abort();
  }, [api, conversationId, turnId, runId, open, revision, outcome]);
  return state;
}

export function TraceRecord({ trace }: { readonly trace: AnalyticalTrace }) {
  return <section aria-label="Recorded personal AI trace" className="flex flex-col gap-1 text-sm [overflow-wrap:anywhere]">
    <p>Model: {trace.model} · prompt version: {trace.prompt_version}</p>
    <p>Provider: {trace.provider ?? "Not recorded"}</p>
    <p>Thinking effort: {trace.reasoning ? effortLabels[trace.reasoning.effort] : "Not recorded"} · time budget: {trace.reasoning ? `${trace.reasoning.time_budget_seconds / 60} minutes` : "Not recorded"}</p>
    {trace.reasoning && <p>Effort capability version: {trace.reasoning.capability_registry_version}</p>}
    <p>Recorded outcome: {trace.outcome} · model dispatches: {trace.dispatches}</p>
    <p>Run <code className="font-mono text-xs">{trace.run_id}</code></p>
    <h4 className="mt-2 font-medium">Recorded usage</h4>
    {trace.usage.length === 0 ? <p className="text-muted-foreground">No usage recorded. This does not imply zero usage.</p> :
      <ul className="flex flex-col gap-1">{trace.usage.map((usage, index) => <li key={index}>Request {usage.request}: input {usage.input_tokens} · output {usage.output_tokens} · total {usage.total_tokens} tokens</li>)}</ul>}
    <h4 className="mt-2 font-medium">Recorded tool calls</h4>
    {trace.tools.length === 0 && <p className="text-muted-foreground">No tool calls recorded.</p>}
    {trace.tools.map((tool, index) => <details key={index} className="rounded-md border border-border px-2 py-1">
      <summary className="cursor-pointer">Call {tool.sequence} · {tool.call.tool} · {tool.outcome}</summary>
      <p>Tool version: {tool.tool_version} · plugin: {tool.plugin ?? "Not recorded"}</p>
      {tool.refusal && <p>Refusal: {tool.refusal}</p>}
      <pre className="property-value">{JSON.stringify(tool.call, null, 2)}</pre>
      <p>Output digest: <code className="font-mono text-xs">{tool.output_sha256 || "Not recorded"}</code> · references: {tool.reference_ids.length}</p>
    </details>)}
  </section>;
}

export function PersonalAITrace(props: TraceScope & { readonly outcome: string }) {
  return <TraceDisclosure key={JSON.stringify([props.conversationId, props.turnId, props.runId])} {...props} />;
}

function TraceDisclosure(props: TraceScope & { readonly outcome: string }) {
  const [open, setOpen] = useState(false);
  const [revision, setRevision] = useState(0);
  const state = useAnalyticalTrace(props, open, revision, props.outcome);
  return <details className="mt-3 border-t border-border pt-2 text-sm" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary className="cursor-pointer py-1">Organisation AI trace · only you can see this trace</summary>
    {open && <div className="flex flex-col items-start gap-2">
      <p className="text-muted-foreground">Read-only execution metadata for this private turn. No hidden reasoning is stored or shown.</p>
      <button type="button" className={buttonVariants({ variant: "outline", size: "sm" })} disabled={state.kind === "loading"}
        onClick={() => setRevision(current => current + 1)}>Refresh trace</button>
      {state.kind === "loading" && <p role="status">Loading trace…</p>}
      {state.kind === "error" && <p className="text-destructive" role="alert">{state.message}</p>}
      {state.kind === "ready" && <TraceRecord trace={state.trace} />}
    </div>}
  </details>;
}
