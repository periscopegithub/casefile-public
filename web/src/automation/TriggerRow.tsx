import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { toast } from "sonner";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { GatedButton } from "../data/GatedButton";
import { useApproval } from "../data/useApproval";
import type { Eligibility } from "../data/useApproval";
import { Button } from "../ui/button";
import { useAutomationUrl } from "./automationUrl";
import { triggerStatusText } from "./triggerContracts";
import type { TriggerEntry } from "./triggerContracts";
import { TriggerFirings } from "./TriggerFirings";
import { activateTrigger, triggerApprovalPath } from "./triggerRequests";

type Control = { readonly key: string; readonly label: string; readonly name?: string; readonly version: number | null;
  readonly done: string; readonly primary: boolean };

function Gate({ eligibility, controls, busy, onAct }: {
  readonly eligibility: Eligibility; readonly controls: readonly Control[]; readonly busy: boolean;
  readonly onAct: (control: Control) => void;
}): ReactNode {
  if (!controls.length || eligibility.status === "idle") return null;
  if (eligibility.status === "loading") {
    return <p role="status" className="text-sm text-muted-foreground">Checking who can approve…</p>;
  }
  if (eligibility.status === "error") {
    return (
      <div className="flex items-center gap-2">
        <p role="alert" className="text-sm text-destructive">{eligibility.error}</p>
        <Button type="button" variant="outline" size="sm" onClick={eligibility.reload}>Retry</Button>
      </div>
    );
  }
  return controls.map(control => eligibility.can_approve
    ? <Button key={control.key} type="button" variant={control.primary ? "default" : "outline"} disabled={busy}
      {...(control.name ? { "aria-label": control.name } : {})} onClick={() => onAct(control)}>{control.label}</Button>
    : <GatedButton key={control.key} label={control.label} reason={eligibility.reason ?? ""} />);
}

export function TriggerRow({ entry, focused, onEdit, onChanged }: {
  readonly entry: TriggerEntry; readonly focused: boolean; readonly onEdit: () => void; readonly onChanged: () => void;
}) {
  const api = useApi();
  const [, setTrigger] = useAutomationUrl();
  const [busy, setBusy] = useState(false);
  const [refusal, setRefusal] = useState("");
  const ref = useRef<HTMLDivElement>(null);
  const { id, label, description } = entry.definition;
  const active = entry.active_version;
  const latest = entry.latest_version;
  const offersActivate = active !== latest;
  const latestApproval = useApproval(offersActivate ? triggerApprovalPath(id, latest) : null);
  const activeApproval = useApproval(active !== null ? triggerApprovalPath(id, active) : null);
  useEffect(() => { if (focused) ref.current?.scrollIntoView?.({ block: "nearest" }); }, [focused]);

  const activateControls: readonly Control[] = offersActivate
    ? [{ key: "activate", label: `Activate version ${latest}`, version: latest, done: `Version ${latest} of ${label} is active`,
      primary: true }]
    : [];
  const activeControls: readonly Control[] = active === null ? [] : [
    ...(entry.status === "paused"
      ? [{ key: "resume", label: "Resume", name: `Resume ${label}`, version: active, done: `${label} resumed`, primary: true }]
      : []),
    { key: "deactivate", label: "Deactivate", name: `Deactivate ${label}`, version: null, done: `${label} is inactive`,
      primary: false },
  ];

  async function act(control: Control) {
    setBusy(true); setRefusal("");
    try {
      await activateTrigger(api, entry, control.version);
      toast.success(control.done);
    } catch (cause: unknown) {
      setRefusal(await errorMessage(cause));
    } finally {
      setBusy(false);
      onChanged();
    }
  }

  return (
    <div ref={ref} role="group" aria-label={`Trigger ${label}`}
      className="flex flex-col gap-3 rounded-xl border border-border bg-card p-4 text-sm text-card-foreground">
      <div className="flex items-start justify-between gap-4">
        <div className="flex flex-col gap-1">
          <strong className="text-base font-semibold">{label}</strong>
          {entry.status === "paused"
            ? <p className="font-medium text-destructive">{triggerStatusText(entry)}</p>
            : <p className="text-muted-foreground">{triggerStatusText(entry)}</p>}
          {entry.activated_by && active !== null
            && <p className="text-muted-foreground">{`Activated by ${entry.activated_by} · version ${active}`}</p>}
          {active !== null && latest > active
            && <p className="text-muted-foreground">{`Version ${latest} is saved but not active`}</p>}
          <p className="text-muted-foreground">
            {entry.last_fired_at ? `Last fired ${new Date(entry.last_fired_at).toLocaleString()}` : "Not fired yet"}
          </p>
          {description && <p>{description}</p>}
        </div>
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Button type="button" variant="outline" aria-expanded={focused} aria-label={`Firings for ${label}`}
            onClick={() => setTrigger(focused ? null : id)}>Firings</Button>
          <Button type="button" variant="outline" aria-label={`New version of ${label}`} onClick={onEdit}>New version</Button>
          <Gate eligibility={latestApproval} controls={activateControls} busy={busy} onAct={control => void act(control)} />
          <Gate eligibility={activeApproval} controls={activeControls} busy={busy} onAct={control => void act(control)} />
        </div>
      </div>
      {refusal && <p role="alert" className="text-destructive">{refusal}</p>}
      {focused && <TriggerFirings triggerId={id} label={label} revision={entry.revision} />}
    </div>
  );
}
