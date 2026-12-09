import {expect as browserExpect, type Request} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {graphApi, hook, waitSettled} from "../graph/graphTestSupport";
import type {Bundle} from "../test/browserBuild";
import {
  activeTurn, analyticalAnswer, completedTurn, conversation, copilotBundle, currentPath, evidenceRef, feedArticles,
  openCoPilot,
} from "./copilotTestSupport";

let code: Bundle;
beforeAll(async () => { code = await copilotBundle(); }, 120000);

const blank = {query: "", object_id: "", summary_id: "", run_id: "", other_run_id: "", group_index: 0, measure: "", offset: 0,
  object_set: "", other_object_id: "", max_hops: 0, follow_direction: false, object_ids: []};
const pathTrace = (runId: string, outcome: "completed" | "running") => ({run_id: runId, user_id: "cara", model: "model-a",
  context: {runs: []}, prompt_version: "ontograph-copilot-v1", connection_generation: "g1", dispatches: 1, outcome,
  tools: [{sequence: 1, output_sha256: "c".repeat(64), reference_ids: ["ref-1"], tool_version: "analyze-path-v1",
    outcome: "completed", plugin: null, refusal: null,
    call: {...blank, tool: "analyze_path", object_id: "tan", other_object_id: "som", max_hops: 4}}],
  usage: []});
const answer = analyticalAnswer([evidenceRef("ref-1", "E1", "Tan Wei Ming was seen using +65 8777 8888.", "line 4")]);
const graphReplies = () => {
  const graph = graphApi();
  return (path: string, request: Request) => graph.reply(path, request);
};

describe("the co-pilot graph steps", () => {
  it("opens the graph from a suggested graph view only on a click", async () => {
    // Given a completed answer whose recorded steps analysed the path between Tan and Somchai.
    const turn = completedTurn({id: "t1", sequence: 1, question: "What links Tan and Somchai?", analytical: answer});
    const {browser, page, pane, errors} = await openCoPilot(code, "cara", "/", {
      overrides: graphReplies(),
      trace: item => pathTrace(item.run.id, "completed"),
      conversations: [{conversation: conversation("c1", "Tan and Somchai", new Date().toISOString()), turns: [turn],
        last_sequence: 1}]});
    try {
      // Then the answer offers the path as a suggested graph view.
      const views = pane.getByRole("region", {name: "Suggested graph views"});
      const button = views.getByRole("button", {name: "Find path on graph", exact: true});
      await browserExpect(button).toBeVisible({timeout: 10000});
      // And nothing moves to the graph before a click.
      await page.waitForTimeout(1500);
      expect(currentPath(page)).toBe("/");
      // When she clicks it.
      await button.click();
      // Then the graph opens seeded with both people and highlights the path.
      await browserExpect.poll(() => currentPath(page), {timeout: 10000}).toBe("/graph?seed=tan,som");
      await browserExpect.poll(async () => (await hook(page)).highlight?.kind, {timeout: 15000}).toBe("path");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 90000);

  it("changes nothing on the graph while a running turn is polled", async () => {
    // Given cara on the graph with a running answer whose recorded steps already analysed a path.
    const turn = activeTurn({id: "t1", sequence: 1, question: "What links Tan and Somchai?", mode: "personal",
      status: "running"});
    const {browser, page, backend, errors} = await openCoPilot(code, "cara", "/graph?seed=tan", {
      overrides: graphReplies(),
      trace: item => pathTrace(item.run.id, "running"),
      conversations: [{conversation: conversation("c1", "Tan and Somchai", new Date().toISOString()), turns: [turn],
        last_sequence: 1}]});
    try {
      await browserExpect(feedArticles(page)).toHaveCount(1);
      await waitSettled(page);
      const reads = backend.detailReads.length;
      const before = await hook(page);
      // When the running turn is polled twice.
      await browserExpect.poll(() => backend.detailReads.length, {timeout: 12000}).toBeGreaterThanOrEqual(reads + 2);
      await page.waitForTimeout(300);
      // Then the location and the graph's nodes, selection and highlight are unchanged.
      const after = await hook(page);
      expect(currentPath(page)).toBe("/graph?seed=tan");
      expect(after.nodeIds).toEqual(before.nodeIds);
      expect(after.selection).toEqual(before.selection);
      expect(after.highlight).toEqual(before.highlight);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 90000);
});
