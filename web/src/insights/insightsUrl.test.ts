import {describe, expect, it} from "vitest";
import {routeTabs} from "../router/routes";
import {INSIGHTS_URL_OPTIONS, insightsFocus, insightsHref, insightsParsers} from "./insightsUrl";

const url = {tab: "summaries", summary: "s1", dataset: "accounts", run: "r1", dashboard: "d1", version: 2} as const;

describe("the insights URL", () => {
  it("defaults to the Summaries tab and builds deep links in key order", () => {
    // Given the two tabs and the URL keys.
    // Then the tab defaults to Summaries, an unknown tab is not read, and the other keys default to none.
    expect(routeTabs.insights).toEqual(["summaries", "dashboards"]);
    expect(insightsParsers.tab.parse("zzz")).toBeNull();
    expect(insightsParsers.tab.defaultValue).toBe("summaries");
    expect([insightsParsers.summary.defaultValue, insightsParsers.dataset.defaultValue, insightsParsers.run.defaultValue,
      insightsParsers.dashboard.defaultValue]).toEqual(["", "", "", ""]);
    expect(insightsParsers.version.parse("3")).toBe(3);
    expect(INSIGHTS_URL_OPTIONS).toEqual({shallow: false, history: "push"});
    // And links name only the non-empty keys, in the order tab, summary, dataset, run, dashboard, version, encoded.
    expect(insightsHref()).toBe("/insights");
    expect(insightsHref({run: "r1", summary: "s1", tab: "summaries"})).toBe("/insights?tab=summaries&summary=s1&run=r1");
    expect(insightsHref({version: 2, dashboard: "d1", tab: "dashboards"})).toBe("/insights?tab=dashboards&dashboard=d1&version=2");
    expect(insightsHref({tab: "dashboards", summary: "", run: ""})).toBe("/insights?tab=dashboards");
    expect(insightsHref({summary: "s/1", dataset: "a b"})).toBe("/insights?summary=s%2F1&dataset=a+b");
  });

  it("focuses the run, else the summary, and the dashboard on its tab", () => {
    // Given a URL with a summary, a run and a dashboard.
    // Then Summaries focuses the run or else the summary, and Dashboards the dashboard.
    expect(insightsFocus(url)).toBe("r1");
    expect(insightsFocus({...url, run: ""})).toBe("s1");
    expect(insightsFocus({...url, run: "", summary: ""})).toBeNull();
    expect(insightsFocus({...url, tab: "dashboards"})).toBe("d1");
    expect(insightsFocus({...url, tab: "dashboards", dashboard: ""})).toBeNull();
  });
});
