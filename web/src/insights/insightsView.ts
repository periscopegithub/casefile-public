import type { ViewSnapshot } from "../copilot/viewContextContract";
import type { InsightsTab } from "./insightsUrl";

export const INSIGHTS_TAB_LABELS = { summaries: "Summaries", dashboards: "Dashboards" } as const satisfies
  Readonly<Record<InsightsTab, string>>;

export function insightsView(tab: InsightsTab, focus: string | null): ViewSnapshot {
  return { view: "insights", title: `Summaries & dashboards · ${INSIGHTS_TAB_LABELS[tab]}`, object_ids: [], focus_id: focus };
}
