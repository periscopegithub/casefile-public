import { summaryDecisionSchema } from "./summaryContracts";
import type { SummaryGroup, SummaryGroupKey, SummaryRun } from "./summaryContracts";

export function summaryGroupId(group: SummaryGroup): string {
  return JSON.stringify(group.keys.map(key => [key.property, key.kind, key.value]));
}

export function summaryKeyLabel(key: SummaryGroupKey): string {
  switch (key.kind) {
    case "missing": return "Not recorded (missing)";
    case "null": return "null";
    case "string": return JSON.stringify(key.value);
    case "number": return `${key.value} (number)`;
    case "boolean": return String(key.value);
  }
}

export type SummaryComparison = {
  readonly id: string; readonly status: "added" | "changed" | "absent" | "unchanged";
  readonly before: SummaryGroup | null; readonly after: SummaryGroup | null;
};

export function compareSummaryGroups(before: readonly SummaryGroup[], after: readonly SummaryGroup[]): readonly SummaryComparison[] {
  const previous = new Map(before.map(group => [summaryGroupId(group), group]));
  const current = new Map(after.map(group => [summaryGroupId(group), group]));
  const values = (group: SummaryGroup) => JSON.stringify([group.input_rows,
    group.measures.map(item => [item.name, item.op, item.value, item.missing_count, item.null_count]).sort()]);
  return [...new Set([...current.keys(), ...previous.keys()])].map(id => {
    const earlier = previous.get(id) ?? null;
    const later = current.get(id) ?? null;
    return { id, before: earlier, after: later,
      status: !earlier ? "added" : !later ? "absent" : values(earlier) === values(later) ? "unchanged" : "changed" };
  });
}

export function summaryDecision(run: SummaryRun) {
  return summaryDecisionSchema.parse({ ...run, acknowledged: true });
}

export function summaryRunTarget(id: string): string {
  return `summary-run-${encodeURIComponent(id)}`;
}

export function summaryCanPublish(run: SummaryRun, currentVersion: number): boolean {
  return run.status === "ready" && run.expected_version === currentVersion && run.errors.length === 0
    && run.result !== null && run.input_manifest !== null && run.manifest_sha256 !== null
    && run.source_lineage_sha256 !== null && run.result_sha256 !== null && run.lineage_sha256 !== null;
}
