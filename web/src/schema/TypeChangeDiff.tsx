import { useState } from "react";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { cn } from "../lib/utils";
import { CARDINALITY_LABELS, facetText, STATUS_LABELS, typePreviewSchema, valueTypeOf } from "../typeContracts";
import type {
  Classification, ObjectTypeDefinition, TypeChange, TypeChangeRequest, TypePreview, TypeRef, TypeRegistry,
} from "../typeContracts";
import { previewTypeChange } from "./schemaRequests";
import { BANNER_TONES, flagged, ImpactSummary } from "./TypeImpact";

type PropertyDefinition = ObjectTypeDefinition["properties"][number];
export type DiffRow = {
  readonly text: string; readonly reason?: string | undefined; readonly retired?: boolean; readonly note?: string;
};
const SUBJECTS = { object_type: "Object type", link_type: "Link type", value_type: "Value type", interface: "Interface",
  status: "Status" } as const;
const CLASSES: Readonly<Record<Classification["kind"], string>> = {
  compatible: "Compatible: existing records stay valid",
  constraining: "Constraining: records that break the new rules will be flagged",
  refused: "Refused: this change cannot be approved",
};
const quoted = (value: string) => value ? `“${value}”` : "none";

export function diffRows(change: TypeChange, registry: TypeRegistry | null): readonly DiffRow[] {
  const reasons = change.classification.reasons;
  const reasonAt = (path: string, rule?: string) =>
    reasons.find(item => item.path === path && (!rule || item.rule === rule))?.message;
  const typeName = (ref: TypeRef | null) => {
    if (!ref) return "none";
    return `${valueTypeOf(registry, ref)?.label ?? ref.id} · v${ref.version}`;
  };
  const before = change.before, after = change.after;
  if (!after) return [];
  const result: DiffRow[] = [];
  const typeLevel: DiffRow[] = [];
  if (before && before.label !== after.label) typeLevel.push({ text: `Relabelled the type: ${before.label} → ${after.label}`, reason: reasonAt("label") });
  if (before && before.description !== after.description) typeLevel.push({ text: "Changed the description", reason: reasonAt("description") });
  if ("properties" in after) {
    const old = new Map<string, PropertyDefinition>((before && "properties" in before ? before.properties : []).map(item => [item.name, item]));
    const added: DiffRow[] = [], changed: DiffRow[] = [], retired: DiffRow[] = [], constraints: DiffRow[] = [];
    after.properties.forEach((property, index) => {
      const path = `properties.${index}`;
      const previous = old.get(property.name);
      const limit = valueTypeOf(registry, property.value_type);
      if (!previous) {
        added.push({ text: `Added ${property.name}`, reason: reasonAt(path, "added") ?? reasonAt(path),
          ...(property.value_type ? { note: `${typeName(property.value_type)}${limit && facetText(limit) ? `: ${facetText(limit)}` : ""}` } : {}) });
        return;
      }
      if (previous.label !== property.label)
        changed.push({ text: `Relabelled ${property.name}: ${previous.label} → ${property.label}`, reason: reasonAt(`${path}.label`) });
      if (previous.nullable !== property.nullable)
        changed.push({ text: property.nullable ? `${property.name} may be empty` : `${property.name} must have a value`,
          reason: reasonAt(`${path}.nullable`) });
      const sameType = JSON.stringify(previous.value_type) === JSON.stringify(property.value_type);
      const typeReason = reasonAt(`${path}.value_type`);
      const constraint = !sameType ? !property.value_type ? `${property.name} is no longer limited`
        : limit && facetText(limit) ? `${property.name} must be ${facetText(limit)}` : "" : "";
      if (!sameType) changed.push({ text: `${property.name} value type: ${typeName(previous.value_type)} → ${typeName(property.value_type)}`,
        reason: constraint ? undefined : typeReason });
      if (constraint) constraints.push({ text: constraint, reason: typeReason });
      if (!previous.deprecated && property.deprecated)
        retired.push({ text: `Retired ${property.name}`, retired: true, reason: reasonAt(`${path}.deprecated`) });
      if (previous.deprecated && !property.deprecated)
        changed.push({ text: `Restored ${property.name}`, reason: reasonAt(`${path}.deprecated`) });
    });
    result.push(...added, ...changed, ...retired, ...constraints);
  }
  if ("allowed_pairs" in after) {
    const link = before && "allowed_pairs" in before ? before : null;
    for (const side of ["source_label", "target_label"] as const) {
      if ((link?.[side] ?? "") !== after[side]) result.push({ text: `${side === "source_label" ? "Source" : "Target"} label: ${quoted(link?.[side] ?? "")} → ${quoted(after[side])}`,
        reason: reasonAt(side) });
    }
    if (link && link.cardinality !== after.cardinality) result.push({ text: `Cardinality: ${CARDINALITY_LABELS[link.cardinality]} → ${CARDINALITY_LABELS[after.cardinality]}`,
      reason: reasonAt("cardinality") });
    const key = (pair: { readonly source: string; readonly target: string }) => `${pair.source}→${pair.target}`;
    const was = new Set((link?.allowed_pairs ?? []).map(key)), now = new Set(after.allowed_pairs.map(key));
    after.allowed_pairs.forEach((pair, index) => {
      if (!was.has(key(pair))) result.push({ text: `Allows ${pair.source} → ${pair.target}`, reason: reasonAt(`allowed_pairs.${index}`) });
    });
    for (const pair of link?.allowed_pairs ?? []) if (!now.has(key(pair)))
      result.push({ text: `No longer allows ${pair.source} → ${pair.target}`, reason: reasonAt("allowed_pairs") });
  }
  if ("implements" in after) {
    const was = before && "implements" in before ? before.implements : [];
    after.implements.forEach((ref, index) => {
      if (!was.some(item => item.id === ref.id && item.version === ref.version))
        result.push({ text: `Implements ${ref.id} v${ref.version}`, reason: reasonAt(`implements.${index}`) });
    });
    for (const ref of was) if (!after.implements.some(item => item.id === ref.id))
      result.push({ text: `Stops implementing ${ref.id}`, reason: reasonAt("implements") });
  }
  if ("base" in after) {
    const value = before && "base" in before ? before : null;
    const limits = (item: typeof after) => facetText(item) || "no limits";
    if (!value) result.push({ text: `Holds ${after.base} values: ${limits(after)}` });
    else if (limits(value) !== limits(after)) result.push({ text: `Limits: ${limits(value)} → ${limits(after)}`,
      reason: reasons.find(item => item.kind !== "compatible")?.message ?? reasons[0]?.message });
    if (value && value.unit !== after.unit) result.push({ text: `Unit: ${quoted(value.unit)} → ${quoted(after.unit)}` });
  }
  return [...result, ...typeLevel];
}

export function changeRequest(change: TypeChange): TypeChangeRequest {
  return { subject: change.subject, type_kind: change.type_kind, type_id: change.type_id, base_version: change.base_version,
    definition: change.subject === "status" ? null : change.after,
    status: change.subject === "status" ? change.status_after : null, reason: change.reason };
}

function Counts({ preview }: { readonly preview: TypePreview }) {
  return (
    <dl className="grid grid-cols-2 gap-3">
      <div><dt className="text-xs text-muted-foreground">Records moving</dt><dd>{preview.records_to_migrate}</dd></div>
      <div><dt className="text-xs text-muted-foreground">Records flagged</dt><dd>{flagged(preview)}</dd></div>
    </dl>
  );
}

export function TypeChangeDiff({ change, registry, proposedBy, pending }: {
  readonly change: TypeChange; readonly registry: TypeRegistry | null; readonly proposedBy: string;
  readonly pending: boolean;
}) {
  const api = useApi();
  const [live, setLive] = useState<TypePreview | null>(null);
  const [message, setMessage] = useState("");
  const [asked, setAsked] = useState(false);
  const isStatus = change.subject === "status";
  const label = change.after?.label ?? change.before?.label ?? change.type_id;
  const heading = isStatus
    ? `Status of ${change.type_id}: ${change.status_before ? STATUS_LABELS[change.status_before] : "New"} → ${
      change.status_after ? STATUS_LABELS[change.status_after] : "unchanged"}`
    : change.base_version === 0 ? `New ${SUBJECTS[change.subject].toLowerCase()} ${change.type_id}: v1`
      : `${SUBJECTS[change.subject]} ${change.type_id}: v${change.base_version} → v${change.base_version + 1}`;
  const listed = diffRows(change, registry);
  const atProposal = change.impact_at_proposal ? typePreviewSchema.safeParse(change.impact_at_proposal) : null;
  const load = () => {
    if (asked) return;
    setAsked(true);
    previewTypeChange(api, changeRequest(change))
      .then(setLive)
      .catch(async (cause: unknown) => setMessage(await errorMessage(cause)));
  };
  return (
    <div className="flex min-w-0 flex-col gap-2 text-sm break-words">
      <p><strong className="font-semibold">{heading}</strong></p>
      <p className={cn("rounded-md border px-3 py-2", BANNER_TONES[change.classification.kind])}>
        {CLASSES[change.classification.kind]}
      </p>
      {listed.length > 0 && <ul className="flex list-disc flex-col gap-1 pl-5">{listed.map((row, index) =>
        <li key={`${index}:${row.text}`}>
          {row.retired ? <s>{row.text}</s> : row.text}
          {row.note && <small className="block text-xs text-muted-foreground">{row.note}</small>}
          {row.reason && <small className="block text-xs text-muted-foreground">{row.reason}</small>}
        </li>)}</ul>}
      {!listed.length && change.classification.reasons.length > 0 && <ul className="list-disc pl-5">
        {change.classification.reasons.map((reason, index) => <li key={`${index}:${reason.path}`}>{reason.message}</li>)}
      </ul>}
      <p>Why: {change.reason}</p>
      {pending && <details className="rounded-md border border-border px-3 py-2"
        onToggle={event => { if (event.currentTarget.open) load(); }}>
        <summary className="cursor-pointer font-medium">Impact on records you can see</summary>
        <div className="mt-2 flex flex-col gap-2">
          {message ? <p role="alert" className="text-destructive">{message}</p>
            : !live ? <p role="status" className="text-muted-foreground">Checking the impact…</p> : <>
              <ImpactSummary preview={live} subject={{ kind: change.type_kind, label, version: change.base_version + 1,
                isNew: change.base_version === 0, status: isStatus ? change.status_after : null }} live={false} />
              <p className="text-muted-foreground">Counts cover only the records you can read.</p>
            </>}
          {atProposal?.success && <div className="flex flex-col gap-1">
            <p><strong className="font-medium">At proposal</strong> · counted for {proposedBy}</p>
            <Counts preview={atProposal.data} />
          </div>}
        </div>
      </details>}
    </div>
  );
}
