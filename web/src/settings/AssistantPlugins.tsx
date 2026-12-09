import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import { useApi, useSession } from "../api/session";
import { Badge } from "../ui/badge";
import { Button } from "../ui/button";
import { loadAssistantPlugins } from "./assistantPluginsApi";
import type { AssistantPlugins, PluginsState } from "./assistantPluginsApi";
import { AssistantPluginSwitches } from "./AssistantPluginSwitches";

const roleLabels: Readonly<Record<string, string>> = {
  core: "Core", model: "Answer mode", tool: "Graph tool", policy: "Policy", context: "Context", loop: "Answer loop",
  observer: "Observer",
};
const modeLabels: Readonly<Record<string, string>> = {
  evidence_search: "Evidence search", live: "Live AI", personal: "Personal AI",
};
const NBSP = " ";

function counted(count: number, singular: string, plural: string): string {
  return `${count} ${count === 1 ? singular : plural}`.replaceAll(" ", NBSP);
}

export function AssistantPluginsView({ tree, children }: { readonly tree: AssistantPlugins; readonly children?: ReactNode }) {
  const profile = /\bprofile$/i.test(tree.profile.trim()) ? tree.profile : `${tree.profile} profile`;
  const modes = tree.modes.length
    ? tree.modes.map(mode => (modeLabels[mode] ?? mode).replaceAll(" ", NBSP)).join(", ") : "none";
  return (
    <section aria-label="Assistant plugins" className="flex flex-col gap-3 text-sm">
      <h4 className="font-semibold">Assistant plugins · {profile}</h4>
      {tree.description && <p className="text-muted-foreground">{tree.description}</p>}
      {tree.controls?.saved_switches_out_of_scope && (
        <p role="status" className="rounded-lg border border-border bg-muted/40 px-3 py-2">
          Saved switches no longer apply to this release. The current profile is shown; earlier switches have not been
          re-applied.
        </p>
      )}
      <p className="text-muted-foreground">
        Prompt version: <span className="font-mono text-foreground">{tree.prompt_version}</span> · Modes:{NBSP}{modes}
        {" · "}{counted(tree.tools.length, "graph tool", "graph tools")}
      </p>
      {tree.disabled.length > 0 && (
        <p className="text-muted-foreground">Turned off in this profile: {tree.disabled.join(", ")}</p>
      )}
      <p className="text-muted-foreground">
        The deployment profile sets this list; mandatory plugins cannot be turned off. See PLUGINS.md.
      </p>
      <h5 className="font-semibold">Plugins in this profile ({tree.plugins.length})</h5>
      <ul role="list" aria-label="Active assistant plugins" className="flex flex-col divide-y divide-border">
        {tree.plugins.map(plugin => (
          <li key={plugin.id} data-plugin={plugin.id} data-mandatory={plugin.mandatory ? "true" : "false"}
            className="flex flex-col gap-1 py-2">
            <div className="flex flex-wrap items-center gap-2">
              <strong className="font-mono">{plugin.id}</strong>
              <Badge variant="secondary">{roleLabels[plugin.role] ?? plugin.role}</Badge>
              {plugin.mandatory && <Badge variant="outline">Mandatory · always on</Badge>}
              <span className="text-xs text-muted-foreground">version {plugin.version}</span>
            </div>
            {plugin.plugin !== `harbor/${plugin.id}` && (
              <p className="text-xs text-muted-foreground">Plugin: {plugin.plugin}</p>
            )}
            {plugin.description && <p className="whitespace-pre-line">{plugin.description}</p>}
          </li>
        ))}
      </ul>
      {children}
    </section>
  );
}

export function AssistantPluginsSection({ owner }: { readonly owner: boolean }) {
  const { token } = useSession();
  return owner ? <AssistantPluginSettings key={token} /> : null;
}

function AssistantPluginSettings() {
  const api = useApi();
  const [state, setState] = useState<PluginsState>({ kind: "none" });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    loadAssistantPlugins(api, controller.signal).then(setState, () => undefined);
    return () => controller.abort();
  }, [api, attempt]);
  if (state.kind === "error") {
    return (
      <div className="flex items-center gap-3">
        <p role="alert" className="text-sm text-destructive">{state.message}</p>
        {state.retry && (
          <Button type="button" variant="outline" size="sm" onClick={() => setAttempt(count => count + 1)}>Try again</Button>
        )}
      </div>
    );
  }
  return state.kind === "ready" ? (
    <AssistantPluginsView tree={state.tree}>
      <AssistantPluginSwitches tree={state.tree} onChange={tree => setState({ kind: "ready", tree })} />
    </AssistantPluginsView>
  ) : null;
}
