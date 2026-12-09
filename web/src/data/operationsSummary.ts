import type { DatasetRevision } from "./datasetContracts";

export function activeQualityLabel(version: number | null): string {
  return version === null ? "None" : `Version ${version}`;
}

export function revisionTargetId(revisionId: string): string {
  return `dataset-revision-${revisionId}`;
}

export function latestQualitySummary(revision: DatasetRevision | null): string {
  if (!revision) return "No run yet";
  const report = revision.quality_report;
  if (!report) {
    if (revision.status === "queued" || revision.status === "running") return "Pending evaluation";
    return revision.status === "blocked" ? "Blocked · quality not evaluated" : "Not evaluated";
  }
  const blockingFailed = report.results.filter(result => result.severity === "blocking" && result.status === "failed").length;
  const blockingUnevaluable = report.results.filter(result => result.severity === "blocking" && result.status === "not_evaluable").length;
  const warnings = report.results.filter(result => result.severity === "warning" && result.status === "failed").length;
  const unevaluable = report.results.filter(result => result.status === "not_evaluable").length;
  if (blockingFailed || blockingUnevaluable || revision.status === "blocked") {
    const reasons = [blockingFailed && `${blockingFailed} blocking failed`, blockingUnevaluable && `${blockingUnevaluable} blocking not evaluable`].filter(Boolean);
    return `Blocked${reasons.length ? ` · ${reasons.join(" · ")}` : " · validation"}`;
  }
  if (warnings) return `Warning · ${warnings} failed${unevaluable ? ` · ${unevaluable} not evaluable` : ""}`;
  if (unevaluable) return `Not evaluable · ${unevaluable} checks`;
  return `Passed · ${report.results.length} ${report.results.length === 1 ? "check" : "checks"}`;
}
