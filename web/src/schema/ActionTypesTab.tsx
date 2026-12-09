import { useState } from "react";
import { z } from "zod";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { useChanges } from "../api/useChanges";
import { GatedButton } from "../data/GatedButton";
import { APPROVAL_FAILED, useApproval } from "../data/useApproval";
import type { Eligibility } from "../data/useApproval";
import { useLoad } from "../data/useLoad";
import { cn } from "../lib/utils";
import { actionTypeListSchema } from "../proposals/proposalContracts";
import type { ActionTypeEntry } from "../proposals/proposalContracts";
import { Button } from "../ui/button";
import { Textarea } from "../ui/textarea";
import { ACTION_STARTER, editText, reviewText } from "./actionTypeModel";
import { activateActionType, actionApprovalPath, loadActionLog, saveActionType } from "./schemaRequests";
import type { ActionLogItem } from "./schemaRequests";
import { useSchemaUrl } from "./schemaUrl";

export const ACTION_TYPES_FAILED = "Unable to load the action types. Check your connection and try again.";
const idSchema = z.object({ id: z.string().min(1) });

function Decision({ eligibility, label, name, busy, onDecide }: {
  readonly eligibility: Eligibility; readonly label: string; readonly name: string; readonly busy: boolean;
  readonly onDecide: () => void;
}) {
  switch (eligibility.status) {
    case "idle": return null;
    case "loading": return <p role="status" className="text-xs text-muted-foreground">Checking who can approve…</p>;
    case "error": return <div className="flex items-center gap-2">
      <p role="alert" className="text-xs text-destructive">{APPROVAL_FAILED}</p>
      <Button type="button" variant="outline" size="sm" onClick={eligibility.reload}>Retry</Button>
    </div>;
    case "ready": return eligibility.can_approve
      ? <Button type="button" variant="outline" disabled={busy} aria-label={name} onClick={onDecide}>{label}</Button>
      : <GatedButton label={label} reason={eligibility.reason ?? ""} />;
  }
}

export function ActionTypeRow({ entry, onLog, onEdit, onChanged, focused = false }: {
  readonly entry: ActionTypeEntry; readonly onLog: (id: string) => void; readonly onEdit: (entry: ActionTypeEntry) => void;
  readonly onChanged: () => void; readonly focused?: boolean;
}) {
  const api = useApi();
  const { definition } = entry;
  const offerActivate = !entry.builtin && entry.active_version !== entry.latest_version;
  const offerDeactivate = !entry.builtin && entry.active_version !== null;
  const activation = useApproval(offerActivate ? actionApprovalPath(definition.id, entry.latest_version) : null);
  const deactivation = useApproval(offerDeactivate && entry.active_version !== null
    ? actionApprovalPath(definition.id, entry.active_version) : null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const activate = (version: number | null) => {
    if (busy) return;
    setBusy(true);
    setMessage("");
    activateActionType(api, entry, version)
      .then(() => { setBusy(false); onChanged(); })
      .catch(async (cause: unknown) => { setMessage(await errorMessage(cause)); setBusy(false); });
  };
  const meta = entry.builtin ? `${definition.id} · ${reviewText(definition.review)}`
    : `${definition.id} · latest v${entry.latest_version} · ${entry.active_version
      ? `active v${entry.active_version}` : "not active"} · ${reviewText(definition.review)}`;
  return (
    <div role="group" aria-label={`Action type ${definition.label}`}
      className={cn("flex items-start justify-between gap-4 rounded-md border border-border p-3", focused && "ring-1 ring-ring")}>
      <div className="flex min-w-0 flex-col gap-0.5 text-sm">
        <strong className="font-medium">{definition.label}</strong>
        <small className="text-xs text-muted-foreground">{meta}</small>
        {!entry.builtin && definition.description && <small className="text-xs">{definition.description}</small>}
        {!entry.builtin && entry.draft && entry.active_version !== null && <small className="text-xs">
          Draft v{entry.latest_version} is saved; proposals use v{entry.active_version} until it is activated.
        </small>}
        {message && <p role="alert" className="text-xs text-destructive">{message}</p>}
      </div>
      <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
        <Button type="button" variant="outline" disabled={busy} aria-label={`Log for ${definition.label}`}
          onClick={() => onLog(definition.id)}>Log</Button>
        {!entry.builtin && <Button type="button" variant="outline" disabled={busy}
          aria-label={`New version of ${definition.label}`} onClick={() => onEdit(entry)}>New version</Button>}
        {offerActivate && <Decision eligibility={activation} label={`Activate v${entry.latest_version}`}
          name={`Activate v${entry.latest_version} of ${definition.label}`} busy={busy}
          onDecide={() => activate(entry.latest_version)} />}
        {offerDeactivate && <Decision eligibility={deactivation} label="Deactivate" name={`Deactivate ${definition.label}`}
          busy={busy} onDecide={() => activate(null)} />}
      </div>
    </div>
  );
}

export function ActionTypesTab() {
  const api = useApi();
  const [url, setUrl] = useSchemaUrl();
  const list = useLoad("action-types", actionTypeListSchema, ACTION_TYPES_FAILED);
  const reload = list.reload;
  useChanges({ onChange: entry => { if (entry.topics.includes("actions")) reload(); }, onRestart: reload });
  const [editing, setEditing] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [log, setLog] = useState<{ readonly id: string; readonly items: readonly ActionLogItem[] } | null>(null);
  const entries = list.value ?? [];
  const custom = entries.filter(entry => !entry.builtin);
  async function save() {
    if (editing === null) return;
    let definition: unknown;
    try { definition = JSON.parse(editing); } catch { setMessage("The definition is not valid JSON."); return; }
    const id = idSchema.safeParse(definition);
    if (!id.success) { setMessage("id: give the type an id."); return; }
    setBusy(true);
    setMessage("");
    try {
      await saveActionType(api, definition, id.data.id);
      setEditing(null);
      reload();
    } catch (cause: unknown) {
      setMessage(await errorMessage(cause));
    } finally { setBusy(false); }
  }
  async function showLog(id: string) {
    setMessage("");
    setUrl({ action: id });
    try { setLog({ id, items: await loadActionLog(api, id) }); } catch (cause: unknown) { setMessage(await errorMessage(cause)); }
  }
  const row = (entry: ActionTypeEntry) => <ActionTypeRow key={entry.definition.id} entry={entry}
    focused={entry.definition.id === url.action} onLog={id => void showLog(id)} onChanged={reload}
    onEdit={item => { setMessage(""); setEditing(editText(item)); }} />;
  return (
    <section className="flex flex-col gap-4" aria-label="Action types">
      <div className="flex items-start justify-between gap-4">
        <p className="text-sm text-muted-foreground">
          Each type defines what a proposal may change and how it is reviewed. Everyone with a Team may propose; custom types
          take effect only after an eligible approver activates them.
        </p>
        <Button type="button" variant="outline" disabled={busy}
          onClick={() => { setMessage(""); setEditing(JSON.stringify(ACTION_STARTER, null, 2)); }}>New type</Button>
      </div>
      {list.status === "error" && <div role="alert" className="flex items-center gap-3 text-sm text-destructive">
        <p>{list.error}</p>
        <Button type="button" variant="outline" size="sm" onClick={reload}>Retry</Button>
      </div>}
      {list.status === "loading" && <p role="status" className="text-sm text-muted-foreground">Loading action types…</p>}
      {message && <p role="alert" className="text-sm text-destructive">{message}</p>}
      {editing !== null && <div className="flex flex-col gap-2 rounded-md border border-border p-3">
        <label htmlFor="action-definition" className="text-sm font-medium">Definition (JSON)</label>
        <Textarea id="action-definition" className="font-mono text-xs" value={editing} rows={18} spellCheck={false}
          onChange={event => setEditing(event.target.value)} />
        <div className="flex gap-2">
          <Button type="button" variant="outline" disabled={busy} onClick={() => setEditing(null)}>Cancel</Button>
          <Button type="button" disabled={busy} onClick={() => void save()}>Save version</Button>
        </div>
      </div>}
      {list.status === "ready" && <>
        <h3 className="text-base font-semibold">Custom types</h3>
        {!custom.length && <p className="text-sm text-muted-foreground">No custom types yet.</p>}
        <div className="flex flex-col gap-2">{custom.map(row)}</div>
        <h3 className="text-base font-semibold">Built-in types</h3>
        <div className="flex flex-col gap-2">{entries.filter(entry => entry.builtin).map(row)}</div>
      </>}
      {log && <section className="flex flex-col gap-2 rounded-md border border-border p-3 text-sm" aria-label={`${log.id} log`}>
        <h3 className="text-base font-semibold">Log · {log.id}</h3>
        {!log.items.length ? <p className="text-muted-foreground">No proposals yet.</p>
          : <ul className="flex flex-col gap-1">{log.items.map(item => <li key={item.id}>
            <strong className="font-medium">{item.title}</strong> · v{item.action_version} · {item.status} · proposed by{" "}
            {item.proposed_by}{item.reviewed_by ? ` · reviewed by ${item.reviewed_by}` : ""}</li>)}</ul>}
      </section>}
    </section>
  );
}
