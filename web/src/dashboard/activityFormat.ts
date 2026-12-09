import type { FeedEntry, FeedTopic } from "../changeContracts";

export const HISTORY_PAGE = 25;
export const LIVE_LIMIT = 200;

const CAUSES: Readonly<Record<string, string>> = {
  proposal: "Proposal", dataset_revision: "Dataset revision", import: "Import", import_rollback: "Import rollback",
  job: "Job", seed: "Seed import", marking: "Marking change", type_change: "Type change", action_type: "Action type",
  workspace: "Workspace update", trigger: "Trigger", setup: "Setup", restore: "Restore", reset: "Reset",
  migration: "Migration",
};
const TOPICS: Readonly<Record<FeedTopic, string>> = {
  records: "Records", workspace: "Workspace", jobs: "Jobs", markings: "Markings", types: "Types",
  actions: "Action types", triggers: "Triggers",
};

export function causeLabel(kind: string): string {
  if (Object.hasOwn(CAUSES, kind)) return CAUSES[kind] ?? kind;
  const words = kind.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

// Only an approval applies records for a proposal cause; a submission or a rejection changes the workspace only.
export function activityLabel(entry: FeedEntry): string {
  return entry.cause.kind === "proposal" && entry.records.length > 0 ? "Approved proposal" : causeLabel(entry.cause.kind);
}

export function recordSummary(entry: FeedEntry): string {
  const parts = (["object", "link", "assertion"] as const).flatMap(kind => {
    const count = entry.records.filter(record => record.kind === kind).length;
    return count ? [`${count} ${kind}${count === 1 ? "" : "s"}`] : [];
  });
  return parts.length ? parts.join(", ") + (entry.more_records ? " and more" : "") : "";
}

export function topicLabels(entry: FeedEntry): string {
  return entry.topics.map(topic => TOPICS[topic]).join(", ");
}

export type ActivityRow = { readonly key: number; readonly entry: FeedEntry };

export function sameEntry(a: FeedEntry, b: FeedEntry): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

export function prependLive(live: readonly ActivityRow[], row: ActivityRow): ActivityRow[] {
  return [row, ...live].slice(0, LIVE_LIMIT);
}

export function withoutHistory(live: readonly ActivityRow[], history: readonly FeedEntry[]): ActivityRow[] {
  return live.filter(row => !history.some(entry => sameEntry(entry, row.entry)));
}
