import { useEffect, useRef, useState } from "react";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { Button } from "../ui/button";
import { loadAssistantPlugins, switchAssistantPlugin } from "./assistantPluginsApi";
import type { AssistantPlugins, PluginChange } from "./assistantPluginsApi";
import { ClearOldAssistantSwitches } from "./ClearOldAssistantSwitches";

type Confirmation = { readonly change: PluginChange; readonly count: number };

export function AssistantPluginSwitches({ tree, onChange }: {
  readonly tree: AssistantPlugins; readonly onChange: (tree: AssistantPlugins) => void;
}) {
  const api = useApi();
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<Confirmation | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const request = useRef<AbortController | null>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);
  const confirm = useRef<HTMLButtonElement | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  useEffect(() => { if (pending) confirm.current?.focus(); }, [pending]);
  const close = () => { setPending(null); trigger.current?.focus(); };

  async function prepare(id: string, enabled: boolean) {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setBusy(true); setError(""); setNotice("");
    try {
      const state = await loadAssistantPlugins(api, controller.signal);
      if (controller.signal.aborted) return;
      if (state.kind !== "ready") {
        throw new Error(state.kind === "error" ? state.message : "Plugin controls are no longer available to this account.");
      }
      onChange(state.tree);
      const controls = state.tree.controls;
      const current = controls?.choices.find(choice => choice.id === id);
      if (!controls || !current) throw new Error("This plugin can no longer be changed. Refresh the list.");
      if (current.enabled === enabled) { setNotice("The plugin already has that setting."); return; }
      setPending({ change: { id, enabled, expected_scope: controls.scope, expected_revision: controls.revision },
        count: controls.queued + controls.running });
    } catch (cause: unknown) {
      const message = await errorMessage(cause);
      if (!controller.signal.aborted) setError(message);
    } finally { if (!controller.signal.aborted) setBusy(false); }
  }

  async function apply(confirmation: Confirmation) {
    const controller = new AbortController();
    request.current = controller;
    setBusy(true); setError("");
    try {
      const updated = await switchAssistantPlugin(api, confirmation.change, controller.signal);
      if (controller.signal.aborted) return;
      onChange(updated);
      setNotice("Plugin settings updated. Affected questions stop; no automatic retry.");
    } catch (cause: unknown) {
      const message = await errorMessage(cause);
      if (!controller.signal.aborted) setError(message);
    } finally {
      if (!controller.signal.aborted) { setBusy(false); close(); }
    }
  }

  if (!tree.controls) return null;
  return (
    <section aria-label="Optional assistant plugins" className="flex flex-col gap-3 border-t border-border pt-3">
      <ClearOldAssistantSwitches tree={tree} onChange={onChange} />
      <h5 className="font-semibold">Optional tools and context</h5>
      <p className="text-muted-foreground">
        These settings apply to everyone. Mandatory plugins stay on; model settings are managed above.
      </p>
      <ul role="list" className="flex flex-col gap-2">
        {tree.controls.choices.map(choice => (
          <li key={choice.id} className="flex items-center justify-between gap-3">
            <span className="font-mono">{choice.id}</span>
            <Button type="button" role="switch" aria-checked={choice.enabled} aria-label={choice.id}
              variant={choice.enabled ? "default" : "outline"} size="sm" className="min-w-12"
              disabled={busy || pending !== null}
              onClick={event => { trigger.current = event.currentTarget; void prepare(choice.id, !choice.enabled); }}>
              {choice.enabled ? "On" : "Off"}
            </Button>
          </li>
        ))}
      </ul>
      {pending && (
        <div role="alertdialog" aria-label="Confirm assistant plugin change"
          className="flex flex-col gap-3 rounded-lg border border-primary px-4 py-3"
          onKeyDown={event => { if (event.key === "Escape" && !busy) { event.stopPropagation(); close(); } }}>
          <p>
            Turn {pending.change.enabled ? "on" : "off"} {pending.change.id}? This stops {pending.count}{" "}
            {pending.count === 1 ? "question" : "questions"} in progress. Their askers see the reason and can ask again. No
            automatic retry.
          </p>
          <div className="flex gap-2">
            <Button ref={confirm} type="button" disabled={busy} onClick={() => void apply(pending)}>
              Confirm plugin change
            </Button>
            <Button type="button" variant="outline" disabled={busy} onClick={close}>Cancel plugin change</Button>
          </div>
        </div>
      )}
      {busy && <p role="status">Checking plugin configuration…</p>}
      {notice && <p role="status">{notice}</p>}
      {error && <p role="alert" className="text-destructive">{error}</p>}
    </section>
  );
}
