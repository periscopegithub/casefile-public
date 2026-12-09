import { useMemo, useState } from "react";
import { useViewContext } from "../copilot/viewContext";
import { useLoad } from "../data/useLoad";
import { actionTypeListSchema } from "../proposals/proposalContracts";
import { typeRegistrySchema } from "../typeContracts";
import { Button } from "../ui/button";
import { useAutomationUrl } from "./automationUrl";
import { automationView } from "./automationView";
import type { TriggerEntry } from "./triggerContracts";
import { TriggerEditor } from "./TriggerEditor";
import { TriggerRow } from "./TriggerRow";
import { useTriggers } from "./useTriggers";

const TYPES_FAILED = "Unable to load the object types. Check your connection and try again.";
const ACTIONS_FAILED = "Unable to load the action types. Check your connection and try again.";

export function AutomationPage() {
  const [url] = useAutomationUrl();
  useViewContext(useMemo(() => automationView(url.trigger), [url.trigger]));
  const triggers = useTriggers();
  const types = useLoad("types", typeRegistrySchema, TYPES_FAILED);
  const actions = useLoad("action-types", actionTypeListSchema, ACTIONS_FAILED);
  const [editing, setEditing] = useState<{ readonly entry: TriggerEntry | null } | null>(null);
  const [notice, setNotice] = useState("");
  const startEditing = (entry: TriggerEntry | null) => { setNotice(""); setEditing({ entry }); };

  return (
    <section className="flex flex-col gap-6">
      <div className="flex flex-col gap-1">
        <h1 className="text-xl font-semibold">Automation</h1>
        <p className="text-sm text-muted-foreground">
          A trigger watches a set of records and proposes an action when they change. It acts as the approver who activated
          it; only an eligible approver can activate a version.
        </p>
      </div>
      <section aria-labelledby="triggers-title" className="flex flex-col gap-4">
        <div className="flex items-center justify-between gap-4">
          <h2 id="triggers-title" className="text-lg font-semibold">Triggers</h2>
          <Button type="button" variant="outline" disabled={editing !== null} onClick={() => startEditing(null)}>
            New trigger
          </Button>
        </div>
        {triggers.error && <p role="alert" className="text-sm text-destructive">{triggers.error}</p>}
        {types.error && <p role="alert" className="text-sm text-destructive">{types.error}</p>}
        {actions.error && <p role="alert" className="text-sm text-destructive">{actions.error}</p>}
        {notice && <p role="status" className="text-sm text-muted-foreground">{notice}</p>}
        {editing && <TriggerEditor key={editing.entry?.definition.id ?? ""} entry={editing.entry} registry={types.value}
          actionTypes={actions.value ?? []} onCancel={() => setEditing(null)}
          onSaved={definition => {
            setEditing(null);
            setNotice(`Saved version ${definition.version} of ${definition.label}.`);
            triggers.reload();
          }} />}
        {triggers.status === "loading" && !triggers.entries.length
          && <p role="status" className="text-sm text-muted-foreground">Loading triggers…</p>}
        {triggers.status === "ready" && !triggers.entries.length
          && <p className="text-sm text-muted-foreground">No triggers yet.</p>}
        {triggers.entries.map(entry => (
          <TriggerRow key={entry.definition.id} entry={entry} focused={url.trigger === entry.definition.id}
            onEdit={() => startEditing(entry)} onChanged={triggers.reload} />
        ))}
      </section>
    </section>
  );
}
