import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import type {Reply} from "../test/browserBuild";
import {dashboardState, dashboardVersionJson, GRAPH_PANEL, insightsEntry, insightsLocation, openInsights, params, posts,
  publishedState, TABLE_PANEL, UUID, VIEW_STATE} from "./insightsTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(insightsEntry); }, 60000);

const DASHBOARDS = "/insights?tab=dashboards";
const ONE = "/insights?tab=dashboards&dashboard=dashboard-1";
const SAVING = "Saving creates version 2 from the panels shown here. Earlier versions remain unchanged.";
const FIRST_TEN = "/graph?seed=n1,n2,n3,n4,n5,n6,n7,n8,n9,n10";
const heading = (page: Page, text: string) => page.getByRole("heading", {name: text, exact: true});
const panel = (page: Page, title: string) => page.getByRole("article", {name: `Dashboard panel ${title}`, exact: true});
const button = (page: Page, name: string) => page.getByRole("button", {name, exact: true});

describe("the shared dashboards", () => {
  it("creates a dashboard with a published summary table and a saved graph layout", async () => {
    // Given ana on Dashboards with a published summary run and one saved graph view.
    const {browser, page, errors, log} = await openInsights(code, DASHBOARDS, "ana", {state: publishedState()});
    try {
      // When she starts a dashboard and names it.
      await button(page, "New dashboard").click();
      await page.getByLabel("Dashboard title", {exact: true}).fill("Harbour balances");
      // And she adds a table panel pinned to the published run.
      await button(page, "Add panel").click();
      await page.getByLabel("Panel title", {exact: true}).fill("Balances by currency");
      await page.getByLabel("Panel kind", {exact: true}).selectOption("summary_table");
      await page.getByLabel("Summary", {exact: true}).selectOption("balances");
      await page.getByLabel("Published run to pin", {exact: true}).selectOption("run-1");
      await button(page, "Add selected panel").click();
      // And she adds a graph panel captured from her saved view.
      await button(page, "Add panel").click();
      await page.getByLabel("Panel title", {exact: true}).fill("Harbour network");
      await page.getByLabel("Panel kind", {exact: true}).selectOption("graph_link");
      const source = page.getByLabel("Capture graph from", {exact: true});
      await browserExpect(source.locator("option").first()).toHaveText("Choose one of your saved graph views");
      await browserExpect(source.locator("option", {hasText: "Harbour view · v3"})).toHaveCount(1);
      await browserExpect(page.getByText("A copy of this layout is captured. Later changes to your saved view do not alter "
        + "the dashboard.", {exact: true})).toBeVisible();
      await source.selectOption("view-1");
      await button(page, "Add selected panel").click();
      await button(page, "Create dashboard").click();
      // Then exactly the title and the two panels, in order, are sent.
      await browserExpect.poll(() => posts(log, "/api/dashboards").length).toBe(1);
      expect(posts(log, "/api/dashboards")[0]?.body).toEqual({title: "Harbour balances", request_id: expect.stringMatching(UUID),
        panels: [
          {id: expect.stringMatching(UUID), title: "Balances by currency", kind: "summary_table", summary_id: "balances",
            run_id: "run-1"},
          {id: expect.stringMatching(UUID), title: "Harbour network", kind: "graph_link", state: VIEW_STATE},
        ]});
      // And the saved dashboard opens at version 1 with both panels.
      await browserExpect(heading(page, "Harbour balances · version 1")).toBeVisible();
      await browserExpect(panel(page, "Balances by currency")).toBeVisible();
      await browserExpect(panel(page, "Harbour network")).toBeVisible();
      await browserExpect.poll(async () => params(await insightsLocation(page)).get("dashboard")).toBe("dashboard-1");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("saves a new version with the expected version", async () => {
    // Given ben on ana's dashboard at version 1.
    const {browser, page, errors, log} = await openInsights(code, ONE, "ben", {state: dashboardState()});
    try {
      await browserExpect(heading(page, "Published balances · version 1")).toBeVisible();
      // When he edits it, renames it and moves the table below the graph.
      await button(page, "Edit dashboard").click();
      await browserExpect(page.getByText(SAVING, {exact: true})).toBeVisible();
      await page.getByLabel("Dashboard title", {exact: true}).fill("Published balances (Q3)");
      await page.getByRole("button", {name: "Move panel 1 down", exact: true}).click();
      await button(page, "Save new dashboard version").click();
      // Then the new version expects version 1 and keeps each panel's pinned reference.
      const path = "/api/dashboards/dashboard-1/versions";
      await browserExpect.poll(() => posts(log, path).length).toBe(1);
      expect(posts(log, path)[0]?.body).toEqual({title: "Published balances (Q3)", panels: [GRAPH_PANEL, TABLE_PANEL],
        expected_version: 1, request_id: expect.stringMatching(UUID)});
      // And version 2 opens.
      await browserExpect(heading(page, "Published balances (Q3) · version 2")).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("asks before leaving an unsaved draft and keeps it on Keep editing", async () => {
    // Given two dashboards and ben editing the first.
    const state = dashboardState();
    const second = dashboardVersionJson({dashboard_id: "dashboard-2", title: "Second board", panels: [TABLE_PANEL]});
    state.dashboards = [...(state.dashboards ?? []), {id: "dashboard-2", title: "Second board", version: 1,
      created_by: "ana", created_at: "2026-11-24T08:00:00+00:00", updated_at: "2026-11-24T08:00:00+00:00"}];
    state.dashboardVersions = {...state.dashboardVersions, "dashboard-2": [second]};
    const {browser, page, errors, log} = await openInsights(code, ONE, "ben", {state});
    try {
      await button(page, "Edit dashboard").click();
      await page.getByLabel("Dashboard title", {exact: true}).fill("Draft title");
      // When he chooses the other dashboard.
      await page.getByLabel("Dashboard", {exact: true}).selectOption("dashboard-2");
      // Then he is asked first.
      const dialog = page.getByRole("dialog", {name: "Leave dashboard editing?"})
        .or(page.getByRole("alertdialog", {name: "Leave dashboard editing?"}));
      await browserExpect(dialog).toBeVisible();
      await browserExpect(dialog.getByText("Your unsaved draft will be discarded. If a save result is uncertain, retry its "
        + "exact request before leaving.", {exact: true})).toBeVisible();
      // When he keeps editing.
      await dialog.getByRole("button", {name: "Keep editing", exact: true}).click();
      // Then the draft and the dashboard stay.
      await browserExpect(dialog).toHaveCount(0);
      await browserExpect(page.getByLabel("Dashboard title", {exact: true})).toHaveValue("Draft title");
      expect(params(await insightsLocation(page)).get("dashboard")).toBe("dashboard-1");
      // When he chooses the other dashboard again and discards the draft.
      await page.getByLabel("Dashboard", {exact: true}).selectOption("dashboard-2");
      await dialog.getByRole("button", {name: "Discard draft and continue", exact: true}).click();
      // Then the other dashboard opens and nothing was saved.
      await browserExpect(heading(page, "Second board · version 1")).toBeVisible();
      await browserExpect.poll(async () => params(await insightsLocation(page)).get("dashboard")).toBe("dashboard-2");
      expect(log.sent.filter(item => item.method === "POST")).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows only the panels the server resolves", async () => {
    // Given a dashboard whose graph panel the server does not resolve for vic.
    const state = {...dashboardState(), hiddenPanels: [GRAPH_PANEL.id]};
    const {browser, page, errors, log} = await openInsights(code, ONE, "vic", {state});
    try {
      // Then only the table panel shows, and nothing marks the absent one.
      await browserExpect(panel(page, "Balances by currency")).toBeVisible();
      expect(log.gets).toContain(`/api/dashboards/dashboard-1/versions/1/panels/${GRAPH_PANEL.id}`);
      await browserExpect(panel(page, "Harbour network")).toHaveCount(0);
      await browserExpect(page.getByText("Harbour network")).toHaveCount(0);
      await browserExpect(page.getByText(/unavailable/i)).toHaveCount(0);
      await browserExpect(page.getByRole("article", {name: /^Dashboard panel /})).toHaveCount(1);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("opens a graph panel on the graph with its first ten entities", async () => {
    // Given a dashboard with a graph panel of twelve entities.
    const {browser, page, errors} = await openInsights(code, ONE, "vic", {state: dashboardState()});
    try {
      const graph = panel(page, "Harbour network");
      // Then the panel says the graph opens with the first ten and links to them.
      await browserExpect(graph.getByText("The graph opens with the first 10 of 12 entities.", {exact: true})).toBeVisible();
      const link = graph.getByRole("link", {name: "Open in Graph"});
      await browserExpect(link).toHaveAttribute("href", FIRST_TEN);
      // When vic follows it.
      await link.click();
      // Then the graph opens on those ten seeds.
      await browserExpect(heading(page, "Graph stub")).toBeVisible();
      await browserExpect.poll(() => insightsLocation(page)).toBe(FIRST_TEN);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("loads an earlier version and offers Edit only on the latest", async () => {
    // Given a dashboard with versions 1 and 2.
    const state = dashboardState([dashboardVersionJson(),
      dashboardVersionJson({version: 2, title: "Published balances v2", expected_version: 1, panels: [TABLE_PANEL]})]);
    const {browser, page, errors} = await openInsights(code, ONE, "ben", {state});
    try {
      // Then the latest version shows with Edit.
      await browserExpect(heading(page, "Published balances v2 · version 2")).toBeVisible();
      await browserExpect(button(page, "Edit dashboard")).toBeEnabled();
      // When ben loads version 1.
      await page.getByLabel("Version history", {exact: true}).selectOption("1");
      // Then version 1 shows, linked by its number, and cannot be edited.
      await browserExpect(heading(page, "Published balances · version 1")).toBeVisible();
      await browserExpect.poll(async () => params(await insightsLocation(page)).get("version")).toBe("1");
      await browserExpect(panel(page, "Harbour network")).toBeVisible();
      const edit = button(page, "Edit dashboard");
      expect(await edit.count() === 0 || await edit.isDisabled()).toBe(true);
      // When he loads the latest version.
      await button(page, "Load latest version").click();
      // Then version 2 shows again with Edit, and the link names no version.
      await browserExpect(heading(page, "Published balances v2 · version 2")).toBeVisible();
      await browserExpect.poll(async () => params(await insightsLocation(page)).get("version")).toBeNull();
      await browserExpect(button(page, "Edit dashboard")).toBeEnabled();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it.each([401, 403])("clears the catalog titles while it refreshes and after HTTP %s", async status => {
    // Given ben on Dashboards with one shared dashboard, and a refresh the server holds.
    let release: ((reply: Reply) => void) | undefined;
    const intercept = (path: string, call: number) => path !== "/api/dashboards" || call === 1 ? undefined
      : new Promise<Reply>(resolve => { release = resolve; });
    const {browser, page, errors} = await openInsights(code, DASHBOARDS, "ben", {state: dashboardState(), intercept});
    try {
      const select = page.getByLabel("Dashboard", {exact: true});
      const title = select.locator("option", {hasText: "Published balances"});
      await browserExpect(title).toHaveCount(1);
      // When he refreshes the dashboards.
      await button(page, "Refresh dashboards").click();
      await browserExpect.poll(() => release !== undefined).toBe(true);
      // Then the earlier titles are gone while the refresh is pending.
      await browserExpect(title).toHaveCount(0);
      // When the server refuses the refresh.
      release?.({status, json: {detail: "Access revoked"}});
      // Then the refusal shows and no earlier title comes back.
      await browserExpect(page.getByRole("alert")).toHaveText("Access revoked");
      await browserExpect(title).toHaveCount(0);
      await browserExpect(select.locator("option")).toHaveCount(1);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("adds a graph panel after a pending summary choice is cleared", async () => {
    // Given ana adding a panel, with the server holding every read of the summary's runs and versions.
    const held: string[] = [];
    const intercept = (path: string) => {
      if (!path.startsWith("/api/summaries/balances/")) return undefined;
      held.push(path);
      return new Promise<Reply>(() => undefined);
    };
    const {browser, page, errors, log} = await openInsights(code, DASHBOARDS, "ana", {state: publishedState(), intercept});
    try {
      await button(page, "New dashboard").click();
      await page.getByLabel("Dashboard title", {exact: true}).fill("Graph only");
      await button(page, "Add panel").click();
      await page.getByLabel("Panel title", {exact: true}).fill("Graph copy");
      // When she chooses a summary whose runs are still loading, then clears the choice.
      await page.getByLabel("Summary", {exact: true}).selectOption("balances");
      await browserExpect.poll(() => held.length).toBe(2);
      await page.getByLabel("Summary", {exact: true}).selectOption("");
      // And she captures her saved graph view instead.
      await page.getByLabel("Panel kind", {exact: true}).selectOption("graph_link");
      await page.getByLabel("Capture graph from", {exact: true}).selectOption("view-1");
      // Then the graph panel can be added and saved.
      await browserExpect(button(page, "Add selected panel")).toBeEnabled();
      await button(page, "Add selected panel").click();
      await button(page, "Create dashboard").click();
      await browserExpect.poll(() => posts(log, "/api/dashboards").length).toBe(1);
      expect(posts(log, "/api/dashboards")[0]?.body).toEqual({title: "Graph only", request_id: expect.stringMatching(UUID),
        panels: [{id: expect.stringMatching(UUID), title: "Graph copy", kind: "graph_link", state: VIEW_STATE}]});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});
