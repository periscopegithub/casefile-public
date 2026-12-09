import { useEffect, useRef, useState } from "react";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { Button } from "../ui/button";
import { clearOldAssistantSwitches, loadAssistantPlugins, responseStatus } from "./assistantPluginsApi";
import type { AssistantPlugins, PluginRevision } from "./assistantPluginsApi";

export function ClearOldAssistantSwitches({ tree, onChange }: {
  readonly tree: AssistantPlugins; readonly onChange: (tree: AssistantPlugins) => void;
}) {
  const api = useApi();
  const [pending, setPending] = useState<PluginRevision | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const request = useRef<AbortController | null>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const confirmation = useRef<HTMLButtonElement>(null);
  useEffect(() => () => request.current?.abort(), []);
  useEffect(() => { if (pending) confirmation.current?.focus(); }, [pending]);
  const close = () => { setPending(null); trigger.current?.focus(); };

  async function refresh(signal: AbortSignal): Promise<AssistantPlugins | null> {
    const state = await loadAssistantPlugins(api, signal);
    if (signal.aborted) return null;
    switch (state.kind) {
      case "ready": onChange(state.tree); return state.tree;
      case "error": throw new Error(state.message);
      case "none": throw new Error("Plugin controls are no longer available to this account.");
    }
  }

  async function prepare() {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setBusy(true); setError("");
    try {
      const updated = await refresh(controller.signal);
      const controls = updated?.controls;
      if (controls?.saved_switches_out_of_scope) {
        setPending({ expected_scope: controls.scope, expected_revision: controls.revision });
      }
    } catch (cause: unknown) {
      const message = await errorMessage(cause);
      if (!controller.signal.aborted) setError(message);
    } finally { if (!controller.signal.aborted) setBusy(false); }
  }

  async function clear(revision: PluginRevision) {
    const controller = new AbortController();
    request.current = controller;
    setBusy(true); setError("");
    try {
      const updated = await clearOldAssistantSwitches(api, revision, controller.signal);
      if (!controller.signal.aborted) { setPending(null); onChange(updated); }
    } catch (cause: unknown) {
      const message = await errorMessage(cause);
      if (controller.signal.aborted) return;
      setError(message); close();
      if (responseStatus(cause) === 409) {
        try { await refresh(controller.signal); }
        catch (refreshCause: unknown) {
          const refreshMessage = await errorMessage(refreshCause);
          if (!controller.signal.aborted) setError(`${message} ${refreshMessage}`);
        }
      }
    } finally { if (!controller.signal.aborted) setBusy(false); }
  }

  const controls = tree.controls;
  if (!controls?.saved_switches_out_of_scope) return null;
  return (
    <div className="flex flex-col gap-3">
      <div>
        <Button ref={trigger} type="button" variant="outline" size="sm" disabled={busy || pending !== null}
          onClick={() => void prepare()}>Clear old switches</Button>
      </div>
      {pending && (
        <div role="alertdialog" aria-label="Clear old switches"
          className="flex flex-col gap-3 rounded-lg border border-primary px-4 py-3"
          onKeyDown={event => {
            if (event.key === "Escape" && !event.nativeEvent.isComposing && !busy) { event.stopPropagation(); close(); }
          }}>
          <p>Remove saved switches for earlier releases? Current switches stay unchanged. This cannot be undone here.</p>
          <div className="flex gap-2">
            <Button ref={confirmation} type="button" disabled={busy} onClick={() => void clear(pending)}>
              Confirm clear old switches
            </Button>
            <Button type="button" variant="outline" disabled={busy} onClick={close}>Keep old switches</Button>
          </div>
        </div>
      )}
      {busy && <p role="status">{pending ? "Clearing old switches…" : "Checking plugin configuration…"}</p>}
      {error && <p role="alert" className="text-destructive">{error}</p>}
    </div>
  );
}
