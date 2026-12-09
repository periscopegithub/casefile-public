import { useMemo, useState } from "react";
import { toast } from "sonner";
import { z } from "zod";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { Textarea } from "../ui/textarea";
import { GatedButton } from "./GatedButton";
import { Field } from "./PipelineValueEditor";
import { qualityActiveSchema, qualityCheckSchema, qualityPolicySchema } from "./qualityContracts";
import type { QualityCheck, QualityPolicy } from "./qualityContracts";
import { policyApprovalPath, useApproval } from "./useApproval";
import type { CurrentVersion } from "./useCurrentVersion";
import { useDataRequest } from "./useDataRequest";
import { useLoad } from "./useLoad";

type CheckDraft = { readonly id: string; readonly name: string; readonly kind: QualityCheck["kind"]; readonly severity: "blocking" | "warning";
  readonly property: string; readonly values: string; readonly minimum: string; readonly maximum: string; readonly percent: string };
const kinds = ["required", "allowed_values", "numeric_range", "row_count", "join_match"] as const;
const POLICIES = z.array(qualityPolicySchema);
const LOAD_FAILED = "Unable to load quality policies. Check your connection and try again.";
const NO_ACTIVE = "Active policy: none. New previews have no quality policy until an approver activates one.";

function draftOf(check: QualityCheck): CheckDraft {
  return { id: check.id, name: check.name, kind: check.kind, severity: check.severity,
    property: "property_name" in check ? check.property_name : "",
    values: check.kind === "allowed_values" ? JSON.stringify(check.values, null, 2) : "",
    minimum: "minimum" in check ? String(check.minimum ?? "") : "",
    maximum: "maximum" in check ? String(check.maximum ?? "") : "",
    percent: check.kind === "join_match" ? String(check.minimum_percent) : "" };
}

function checkOf(draft: CheckDraft): QualityCheck | null {
  const common = { id: draft.id, name: draft.name, severity: draft.severity };
  const bounds = { minimum: draft.minimum === "" ? null : Number(draft.minimum), maximum: draft.maximum === "" ? null : Number(draft.maximum) };
  switch (draft.kind) {
    case "required": return qualityCheckSchema.parse({ ...common, kind: draft.kind, property_name: draft.property });
    case "allowed_values": {
      let values: unknown;
      try { values = JSON.parse(draft.values); }
      catch (cause: unknown) { if (cause instanceof SyntaxError) return null; throw cause; }
      return qualityCheckSchema.parse({ ...common, kind: draft.kind, property_name: draft.property, values });
    }
    case "numeric_range": return qualityCheckSchema.parse({ ...common, kind: draft.kind, property_name: draft.property, ...bounds });
    case "row_count": return qualityCheckSchema.parse({ ...common, kind: draft.kind, ...bounds });
    case "join_match": return qualityCheckSchema.parse({ ...common, kind: draft.kind,
      minimum_percent: draft.percent === "" ? null : Number(draft.percent) });
    default: return draft.kind satisfies never;
  }
}

export function QualityPolicyEditor({ datasetId, current }: { readonly datasetId: string; readonly current: CurrentVersion }) {
  const base = `datasets/${encodeURIComponent(datasetId)}`;
  const listed = useLoad(`${base}/quality-policies`, POLICIES, LOAD_FAILED);
  const active = useLoad(`${base}/quality-policy`, qualityActiveSchema, LOAD_FAILED);
  const [saved, setSaved] = useState<readonly QualityPolicy[]>([]);
  const [selectedVersion, setSelectedVersion] = useState("");
  const [name, setName] = useState("");
  const [checks, setChecks] = useState<CheckDraft[]>([]);
  const [activationAck, setActivationAck] = useState(false);
  const { run, busy, error } = useDataRequest();
  const policies = useMemo(() => {
    const loaded = listed.value ?? [];
    return [...saved.filter(item => !loaded.some(entry => entry.version === item.version)), ...loaded]
      .sort((left, right) => right.version - left.version);
  }, [listed.value, saved]);
  const activeVersion = active.value?.active_version ?? null;
  const selected = policies.find(policy => String(policy.version) === selectedVersion);
  const activatable = !!selected && active.status === "ready" && selected.version !== activeVersion;
  const eligibility = useApproval(activatable ? policyApprovalPath(datasetId, selected.version) : null);
  const loading = listed.status === "loading" || active.status === "loading";
  const loadError = listed.error || active.error;

  function selectVersion(value: string) {
    setSelectedVersion(value); setActivationAck(false);
    const policy = policies.find(item => String(item.version) === value);
    setName(policy?.name ?? ""); setChecks(policy?.checks.map(draftOf) ?? []);
  }
  function updateCheck(index: number, patch: Partial<CheckDraft>) {
    setChecks(list => list.map((check, position) => position === index ? { ...check, ...patch } : check));
    setSelectedVersion(""); setActivationAck(false);
  }
  const parsed = z.array(qualityCheckSchema).safeParse(checks.map(check => {
    try { return checkOf(check); }
    catch (cause: unknown) { if (cause instanceof z.ZodError) return null; throw cause; }
  }));

  return (
    <section aria-label="Dataset quality policy" className="flex flex-col gap-4 rounded-lg border border-border bg-card p-4">
      <h3 className="text-base font-semibold">Quality policy</h3>
      <p className="text-sm text-muted-foreground">
        Checks run against each preview. Versions are immutable; saving a draft does not activate it. Only an eligible
        approver can activate a version.
      </p>
      {loading && <p role="status" className="text-sm text-muted-foreground">Loading quality policies…</p>}
      {(loadError || error) && <div role="alert" className="flex flex-col gap-2 text-sm text-destructive">
        <p>{loadError || error}</p>
        <div>
          <Button type="button" variant="outline" size="sm" disabled={busy}
            onClick={() => { listed.reload(); active.reload(); }}>Reload policies</Button>
        </div>
      </div>}
      {!loading && !loadError && <>
        <p className="text-sm">{activeVersion ? `Active policy: version ${activeVersion}` : NO_ACTIVE}</p>
        <div className="max-w-md">
          <Field label="Policy version">{id => (
            <select id={id} className={SELECT_CLASS} value={selectedVersion} disabled={busy}
              onChange={event => selectVersion(event.target.value)}>
              <option value="">New version draft</option>
              {policies.map(policy => <option key={policy.version} value={policy.version}>Version {policy.version} · {policy.name}</option>)}
            </select>
          )}</Field>
        </div>
        <div className="flex flex-col gap-3">
          <div className="max-w-md">
            <Field label="Policy name">{id => (
              <Input id={id} value={name} maxLength={120} disabled={busy || !!selected} onChange={event => setName(event.target.value)} />
            )}</Field>
          </div>
          {checks.map((check, index) => <fieldset key={check.id} disabled={busy || !!selected}
            className="flex flex-col gap-3 rounded-md border border-border p-3">
            <legend className="px-1 text-sm font-medium">Check {index + 1}</legend>
            <div className="grid grid-cols-3 gap-3">
              <Field label="Name">{id => (
                <Input id={id} value={check.name} maxLength={200} onChange={event => updateCheck(index, { name: event.target.value })} />
              )}</Field>
              <Field label="Kind">{id => (
                <select id={id} className={SELECT_CLASS} value={check.kind}
                  onChange={event => updateCheck(index, { kind: z.enum(kinds).parse(event.target.value) })}>
                  {kinds.map(kind => <option key={kind} value={kind}>{kind.replaceAll("_", " ")}</option>)}
                </select>
              )}</Field>
              <Field label="Severity">{id => (
                <select id={id} className={SELECT_CLASS} value={check.severity}
                  onChange={event => updateCheck(index, { severity: event.target.value === "warning" ? "warning" : "blocking" })}>
                  <option value="blocking">Blocking</option><option value="warning">Warning</option>
                </select>
              )}</Field>
              {(check.kind === "required" || check.kind === "allowed_values" || check.kind === "numeric_range")
                && <Field label="Property name">{id => (
                  <Input id={id} value={check.property} onChange={event => updateCheck(index, { property: event.target.value })} />
                )}</Field>}
              {check.kind === "allowed_values"
                && <Field label="Allowed values (JSON array of strings, numbers, booleans or null)">{id => (
                  <Textarea id={id} value={check.values} onChange={event => updateCheck(index, { values: event.target.value })} />
                )}</Field>}
              {(check.kind === "numeric_range" || check.kind === "row_count") && <>
                <Field label="Minimum">{id => (
                  <Input id={id} type="number" value={check.minimum} onChange={event => updateCheck(index, { minimum: event.target.value })} />
                )}</Field>
                <Field label="Maximum">{id => (
                  <Input id={id} type="number" value={check.maximum} onChange={event => updateCheck(index, { maximum: event.target.value })} />
                )}</Field>
              </>}
              {check.kind === "join_match" && <Field label="Minimum match percent">{id => (
                <Input id={id} type="number" min="0" max="100" value={check.percent}
                  onChange={event => updateCheck(index, { percent: event.target.value })} />
              )}</Field>}
            </div>
            <div>
              <Button type="button" variant="outline" size="sm"
                onClick={() => setChecks(list => list.filter(item => item.id !== check.id))}>Remove check</Button>
            </div>
          </fieldset>)}
          {selected && <div>
            <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => setSelectedVersion("")}>
              Edit as new version
            </Button>
          </div>}
          {!selected && <div className="flex gap-2">
            <Button type="button" variant="outline" disabled={busy || checks.length >= 20} onClick={() => setChecks(list => [...list, {
              id: crypto.randomUUID(), name: "", kind: "required", severity: "blocking", property: "", values: "", minimum: "",
              maximum: "", percent: "",
            }])}>Add check</Button>
            <Button type="button" variant="outline" disabled={busy || !name.trim() || !checks.length || !parsed.success} onClick={() => {
              if (!parsed.success) return;
              void run(async client => {
                const policy = await client.post(`${base}/quality-policies`, { name: name.trim(), checks: parsed.data }, qualityPolicySchema);
                if (policy) {
                  setSaved(list => [policy, ...list.filter(item => item.version !== policy.version)]);
                  setSelectedVersion(String(policy.version)); setActivationAck(false);
                  toast.success(`Policy version ${policy.version} saved`);
                  listed.reload();
                }
              });
            }}>Save new policy version</Button>
          </div>}
          {!parsed.success && !!checks.length && <p role="status" className="text-sm text-muted-foreground">
            Complete every check before saving. Property names and check names are required.
          </p>}
        </div>
        {activatable && <div className="flex flex-col gap-3 rounded-md border border-border p-3">
          {eligibility.status === "loading" && <p role="status" className="text-sm text-muted-foreground">Checking who can approve…</p>}
          {eligibility.status === "error" && <div role="alert" className="flex items-center gap-3 text-sm text-destructive">
            <p>{eligibility.error}</p>
            <Button type="button" variant="outline" size="sm" onClick={eligibility.reload}>Retry</Button>
          </div>}
          {eligibility.status === "ready" && !eligibility.can_approve
            && <div><GatedButton label={`Activate version ${selected.version}`} reason={eligibility.reason ?? ""} /></div>}
          {eligibility.status === "ready" && eligibility.can_approve && <>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" className="size-4 accent-primary" checked={activationAck} disabled={busy}
                onChange={event => setActivationAck(event.target.checked)} />
              I reviewed policy version {selected.version} and understand activation changes the policy for future previews.
            </label>
            <div>
              <Button type="button" disabled={busy || !activationAck || current.version === null} onClick={() => {
                if (current.version === null) return;
                const expected = current.version;
                const version = selected.version;
                void run(async client => {
                  const result = await client.post(`${base}/quality-policies/${version}/activate`, {
                    expected_version: expected, expected_active_version: activeVersion, acknowledged: true,
                  }, qualityActiveSchema);
                  if (result !== null) {
                    setActivationAck(false);
                    toast.success(`Policy version ${version} is active`);
                    listed.reload(); active.reload(); current.reload(); eligibility.reload();
                  }
                });
              }}>Activate version {selected.version}</Button>
            </div>
          </>}
        </div>}
      </>}
    </section>
  );
}
