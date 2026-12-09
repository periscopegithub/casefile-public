import { Link } from "react-router";
import { cn } from "../lib/utils";
import { href } from "../router/routes";
import { STATUS_LABELS } from "../typeContracts";
import type { Classification, TypeKind, TypePreview, TypeStatus } from "../typeContracts";

const RULES: Readonly<Record<string, string>> = {
  kind: "Wrong kind", enum: "Not an allowed value", pattern: "Pattern mismatch", range: "Out of range",
  length: "Wrong length", pair: "Pair not allowed", cardinality: "Too many links", nullable: "Missing value",
};
const plural = (count: number, one: string, many = `${one}s`) => `${count} ${count === 1 ? one : many}`;

export const BANNER_TONES: Readonly<Record<Classification["kind"], string>> = {
  compatible: "border-emerald-500/40 bg-emerald-500/10 text-emerald-200",
  constraining: "border-amber-500/40 bg-amber-500/10 text-amber-200",
  refused: "border-destructive/40 bg-destructive/10 text-destructive",
};

export type ImpactSubject = {
  readonly kind: TypeKind; readonly label: string; readonly version: number; readonly isNew: boolean;
  readonly status?: TypeStatus | null | undefined;
};

export function flagged(preview: TypePreview): number {
  return preview.records_flagged ?? preview.violations.reduce((sum, item) => sum + item.count, 0);
}

export function bannerText(preview: TypePreview, subject: ImpactSubject): string {
  const { kind, reasons } = preview.classification;
  if (kind === "refused") {
    return `Refused: ${reasons.find(item => item.kind === "refused")?.message ?? "this change cannot be made"}`;
  }
  if (kind === "constraining") {
    const count = flagged(preview);
    return `Constraining: ${count ? plural(count, "visible record") : "no visible records"} will be flagged`;
  }
  if (subject.status) return `Compatible: ${subject.label} becomes ${STATUS_LABELS[subject.status]}`;
  if (subject.isNew) return `Compatible: adds ${subject.label} v${subject.version}`;
  const noun = subject.label.toLowerCase();
  if (subject.kind === "object") return `Compatible: every ${noun} moves to v${subject.version}`;
  if (subject.kind === "link") return `Compatible: every ${noun} link moves to v${subject.version}`;
  return `Compatible: ${subject.label} moves to v${subject.version}`;
}

export function ImpactSummary({ preview, subject, live = true }: {
  readonly preview: TypePreview; readonly subject: ImpactSubject; readonly live?: boolean;
}) {
  const { references } = preview;
  const used = [["action types", references.action_types], ["datasets", references.datasets],
    ["saved sets", references.saved_sets]] as const;
  return (
    <div className="flex flex-col gap-3 text-sm">
      <p className={cn("rounded-md border px-3 py-2", BANNER_TONES[preview.classification.kind])}>
        {bannerText(preview, subject)}
      </p>
      {preview.classification.reasons.length > 0 && <ul className="list-disc pl-5 text-muted-foreground">
        {preview.classification.reasons.map((reason, index) => <li key={`${index}:${reason.path}`}>{reason.message}</li>)}
      </ul>}
      <dl className="grid grid-cols-2 gap-3">
        <div className="rounded-md border border-border px-3 py-2">
          <dt className="text-xs text-muted-foreground">Records moving to the new version</dt>
          <dd className="text-lg font-semibold">{preview.records_to_migrate}</dd>
        </div>
        <div className="rounded-md border border-border px-3 py-2">
          <dt className="text-xs text-muted-foreground">Records to be flagged</dt>
          <dd className="text-lg font-semibold">{flagged(preview)}</dd>
        </div>
      </dl>
      {preview.violations.map(item => <div className="flex flex-col gap-1" key={item.rule}>
        <p><strong className="font-medium">{RULES[item.rule] ?? item.rule}</strong> · {plural(item.count, "record")}</p>
        {live && item.records.length > 0 && <ul className="flex flex-col gap-1 pl-2">
          {item.records.slice(0, 20).map(record => <li key={record.id}>
            <Link className="text-primary underline-offset-4 hover:underline" to={href("graph", { seed: [record.id] })}
              aria-label={`Show ${record.name} on the graph`}>{record.name} · {record.id}</Link>
          </li>)}
        </ul>}
      </div>)}
      {preview.stale_proposals.length > 0 && <p>Pending proposals that will go stale: {preview.stale_proposals.join(", ")}</p>}
      {used.some(([, items]) => items.length > 0) && <p>Referenced by {used.filter(([, items]) => items.length > 0)
        .map(([name, items]) => `${name} ${items.join(", ")}`).join("; ")}</p>}
    </div>
  );
}
