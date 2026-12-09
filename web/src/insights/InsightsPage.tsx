import { useMemo } from "react";
import { useViewContext } from "../copilot/viewContext";
import { routeTabs } from "../router/routes";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../ui/tabs";
import { DashboardsTab } from "./DashboardsTab";
import { insightsFocus, useInsightsUrl } from "./insightsUrl";
import type { InsightsTab } from "./insightsUrl";
import { INSIGHTS_TAB_LABELS, insightsView } from "./insightsView";
import { SummariesTab } from "./SummariesTab";

const insightsTabs: readonly string[] = routeTabs.insights;
const isInsightsTab = (value: unknown): value is InsightsTab => typeof value === "string" && insightsTabs.includes(value);

export function InsightsPage() {
  const [url, setUrl] = useInsightsUrl();
  const focus = insightsFocus(url);
  useViewContext(useMemo(() => insightsView(url.tab, focus), [url.tab, focus]));

  const chooseTab = (value: unknown) => {
    if (isInsightsTab(value) && value !== url.tab) setUrl({ tab: value });
  };

  return (
    <section className="flex flex-col gap-6">
      <div className="flex flex-col gap-1">
        <h1 className="text-xl font-semibold">Summaries & dashboards</h1>
        <p className="text-sm text-muted-foreground">
          Reusable counts and exact sums of approved dataset revisions, and shared dashboards of their published results.
        </p>
      </div>
      <Tabs value={url.tab} onValueChange={chooseTab}>
        <TabsList>
          {routeTabs.insights.map(name => <TabsTrigger key={name} value={name}>{INSIGHTS_TAB_LABELS[name]}</TabsTrigger>)}
        </TabsList>
        {routeTabs.insights.map(name => (
          <TabsContent key={name} value={name} className="mt-4">
            {name !== url.tab ? null : name === "summaries" ? <SummariesTab /> : <DashboardsTab />}
          </TabsContent>
        ))}
      </Tabs>
    </section>
  );
}
