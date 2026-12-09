import {expect as browserExpect, type Page, type Request} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {graphApi, hook} from "../graph/graphTestSupport";
import {navigateTo} from "../shell/shellTestSupport";
import type {Bundle, Reply} from "../test/browserBuild";
import {
  STALE_STEP, activeTurn, completedTurn, composer, conversation, copilotBundle, currentPath, feedArticles, openCoPilot,
  step, stepChip, toastText, toolbar,
} from "./copilotTestSupport";
import type {StepSpec} from "./copilotTestSupport";

// Present steps are checked on window.__ontographGraph: copilotBundle builds the whole app in Vite's "test" mode,
// where graphHookEnabled("test", …) installs the hook on /graph.
const SUGGESTIONS = "Suggestions for this view";
const NEXT = "Next steps";

let code: Bundle;
beforeAll(async () => { code = await copilotBundle(); }, 120000);

const today = () => new Date(Date.now() - 60000).toISOString();
const withSteps = (id: string, sequence: number, question: string, nextSteps: readonly StepSpec[]) =>
  completedTurn({id, sequence, question, mode: "personal", nextSteps});
const one = (...turns: ReturnType<typeof completedTurn>[]) =>
  [{conversation: conversation("c1", "Tan and Somchai", today()), turns, last_sequence: turns.length}];
const pageErrors = (errors: readonly string[]) => errors.filter(error => !error.startsWith("Unexpected request"));

function screens(path: string): Reply | undefined {
  if (path === "/api/review/queue") return {json: {tab: "awaiting", items: [], next_offset: null}};
  if (path === "/api/workspace") return {json: {meta: {title: "Ontograph", description: "", synthetic: true, version: 1},
    proposals: [], tasks: [], notes: [], audit: [], evidence: [], ontology: null}};
  if (path === "/api/graph/views") return {json: []};
  if (path === "/api/graph") return {json: {objects: [], links: [], link_types: [], truncated: false, link_violations: {},
    statuses: {}, degrees: {}, source_labels: {}}};
  if (path === "/api/objects/compare-many") return {status: 404, json: {detail: "Object not found"}};
  if (path === "/api/objects/p1/timeline") return {json: {items: [], truncated: false}};
  if (path === "/api/sources") return {json: {items: [], total: 0, page: 1, per_page: 25}};
  return undefined;
}

async function clickAndWaitFor(page: Page, chip: ReturnType<typeof stepChip>, path: string): Promise<void> {
  await chip.click();
  await browserExpect.poll(() => currentPath(page), {timeout: 10000}).toBe(path);
}

describe("the co-pilot chips", () => {
  it("asks for suggestions 800 ms after the view settles and shows them as chips", async () => {
    // Given cara on the dashboard, whose review view has two suggestions.
    const {browser, page, backend, errors} = await openCoPilot(code, "cara", "/", {
      overrides: path => screens(path),
      suggestions: view => view.route === "/review"
        ? [step("Open the review queue", "open_review", {}), step("Ask what is waiting", "ask", {question: "What is waiting for me?"})]
        : []});
    try {
      // When she moves to Review at once.
      const moved = Date.now();
      await navigateTo(page, "/review");
      // Then exactly one suggestion request is sent, for Review, after the view settled and 800 ms more.
      await browserExpect.poll(() => backend.suggestionBodies.length, {timeout: 10000}).toBe(1);
      await page.waitForTimeout(1500);
      expect(backend.suggestionBodies).toHaveLength(1);
      const [request] = backend.suggestionBodies;
      expect(request?.body.view.route).toBe("/review");
      expect(request?.body.view.view).toBe("review");
      expect((request?.at ?? 0) - moved).toBeGreaterThanOrEqual(1100);
      // And the suggestions show as chips.
      await browserExpect(toolbar(page, SUGGESTIONS).getByRole("button")).toHaveText(["Open the review queue", "Ask what is waiting"]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("shows the latest answer's next steps as chips", async () => {
    // Given two completed answers, each with next steps.
    const {browser, page, errors} = await openCoPilot(code, "cara", "/", {conversations: one(
      withSteps("t1", 1, "Who is Tan?", [step("Open Tan", "open_entity", {object_id: "tan"})]),
      withSteps("t2", 2, "Who is Somchai?", [step("Open Somchai", "open_entity", {object_id: "som"}),
        step("Show both on the graph", "open_graph", {object_ids: ["tan", "som"]})]),
    )});
    try {
      const articles = feedArticles(page);
      await browserExpect(articles).toHaveCount(2);
      // Then only the latest answer shows its next steps.
      await browserExpect(toolbar(page, NEXT)).toHaveCount(1);
      await browserExpect(articles.nth(1).getByRole("toolbar", {name: NEXT})).toHaveCount(1);
      await browserExpect(articles.nth(1).getByRole("toolbar", {name: NEXT}).getByRole("button"))
        .toHaveText(["Open Somchai", "Show both on the graph"]);
      await browserExpect(articles.nth(0).getByRole("toolbar", {name: NEXT})).toHaveCount(0);
      await browserExpect(page.getByRole("button", {name: "Open Tan", exact: true})).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("runs a navigate step only when it is clicked", async () => {
    // Given four navigate suggestions and two navigate next steps, one opening entity p1.
    const suggested = [
      step("Show a on the graph", "open_graph", {object_ids: ["a"]}),
      step("Compare a and b", "open_compare", {object_ids: ["a", "b"]}),
      step("Open proposal p1", "open_review", {proposal_id: "p1"}),
      step("Open source E1", "open_source", {evidence_id: "E1"}),
    ];
    const {browser, page, log, errors} = await openCoPilot(code, "cara", "/", {
      overrides: path => screens(path),
      objects: {p1: {type_id: "person", name: "Tan Wei Ming", label: "Person"}},
      suggestions: () => suggested,
      conversations: one(withSteps("t1", 1, "Where next?", [step("List people named tan", "open_entities", {type_id: "person", q: "tan"}),
        step("Open p1", "open_entity", {object_id: "p1"})]))});
    try {
      await browserExpect(toolbar(page, SUGGESTIONS).getByRole("button")).toHaveCount(4, {timeout: 10000});
      await browserExpect(toolbar(page, NEXT).getByRole("button")).toHaveCount(2);
      // Then nothing navigates before a click.
      await page.waitForTimeout(1500);
      expect(currentPath(page)).toBe("/");
      // When each chip is clicked, then the app opens its address.
      await clickAndWaitFor(page, stepChip(page, SUGGESTIONS, "Show a on the graph"), "/graph?seed=a");
      await clickAndWaitFor(page, stepChip(page, SUGGESTIONS, "Compare a and b"), "/entities/compare?ids=a,b");
      await clickAndWaitFor(page, stepChip(page, SUGGESTIONS, "Open proposal p1"), "/review?tab=all&proposal=p1");
      await clickAndWaitFor(page, stepChip(page, SUGGESTIONS, "Open source E1"), "/sources/E1");
      await clickAndWaitFor(page, stepChip(page, NEXT, "List people named tan"), "/entities?type=person&q=tan");
      // And opening an entity reads it first, then opens it under its type.
      expect(log.paths).not.toContain("/api/objects/p1");
      await stepChip(page, NEXT, "Open p1").click();
      await browserExpect.poll(() => log.paths.includes("/api/objects/p1"), {timeout: 5000}).toBe(true);
      await browserExpect.poll(() => currentPath(page), {timeout: 10000}).toBe("/entities/person/p1");
      expect(pageErrors(errors)).toEqual([]);
    } finally { await browser.close(); }
  }, 90000);

  it("runs a present step on the graph and navigates there first when needed", async () => {
    // Given the graph fake, a path suggestion off the graph and a selection suggestion on it.
    const graph = graphApi();
    const {browser, page, errors} = await openCoPilot(code, "cara", "/", {
      overrides: (path: string, request: Request) => graph.reply(path, request),
      suggestions: view => view.view === "graph"
        ? [step("Select Tan", "graph_select", {object_ids: ["tan"]})]
        : [step("Find shortest path between these two", "graph_find_path", {from_id: "tan", to_id: "som"})]});
    try {
      // When she clicks the path step on the dashboard.
      await stepChip(page, SUGGESTIONS, "Find shortest path between these two").click();
      // Then the app opens the graph seeded with both ends and highlights the path.
      await browserExpect.poll(() => currentPath(page), {timeout: 10000}).toBe("/graph?seed=tan,som");
      await browserExpect.poll(async () => (await hook(page)).highlight?.kind, {timeout: 15000}).toBe("path");
      await browserExpect(toastText(page, "2 paths found: 2 hops each.")).toBeVisible();
      // When she clicks the selection step on the graph.
      await stepChip(page, SUGGESTIONS, "Select Tan").click();
      // Then the graph selects Tan without navigating.
      await browserExpect.poll(async () => (await hook(page)).selection, {timeout: 10000}).toEqual(["tan"]);
      expect(currentPath(page)).toBe("/graph?seed=tan,som");
      await browserExpect(toastText(page, "Selected 1 entities on the canvas.")).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 90000);

  it("opens the prefilled proposal dialog for a propose step and never submits it", async () => {
    // Given suggestions to propose a link between Tan and Somchai and to propose a task.
    const {browser, page, sent, proposalLog, errors} = await openCoPilot(code, "cara", "/", {
      objects: {tan: {type_id: "person", name: "Tan Wei Ming", label: "Person"},
        som: {type_id: "person", name: "Somchai Rattanakorn", label: "Person"}},
      suggestions: () => [step("Propose a link between these two", "propose_link", {source_id: "tan", target_id: "som"}),
        step("Propose a manifest check", "propose_task", {title: "Check the manifest"})]});
    try {
      // When she clicks the link step.
      await stepChip(page, SUGGESTIONS, "Propose a link between these two").click();
      // Then the proposal dialog opens with both people filled in.
      const dialog = page.getByRole("dialog", {name: "Propose a change"});
      await browserExpect(dialog).toBeVisible();
      await browserExpect(dialog).toContainText("Tan Wei Ming");
      await browserExpect(dialog).toContainText("Somchai Rattanakorn");
      // When she cancels and clicks the task step.
      await dialog.getByRole("button", {name: "Cancel", exact: true}).click();
      await browserExpect(dialog).toHaveCount(0);
      await stepChip(page, SUGGESTIONS, "Propose a manifest check").click();
      // Then the dialog opens with the title filled in.
      await browserExpect(dialog).toBeVisible();
      await browserExpect(dialog.getByLabel("Title", {exact: true})).toHaveValue("Check the manifest");
      await dialog.getByRole("button", {name: "Cancel", exact: true}).click();
      await browserExpect(dialog).toHaveCount(0);
      // And no proposal was ever posted.
      expect(sent.filter(item => item.path === "/api/proposals")).toEqual([]);
      expect(proposalLog.proposals).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("sends an ask step's question with the current view", async () => {
    // Given cara with a typed draft and an ask suggestion.
    const {browser, page, backend, errors} = await openCoPilot(code, "cara", "/", {
      suggestions: () => [step("Ask what changed", "ask", {question: "What changed this week?"})]});
    try {
      await composer(page).fill("My own draft question");
      // When she clicks the ask chip.
      await stepChip(page, SUGGESTIONS, "Ask what changed").click();
      // Then its question is sent with the current view.
      await browserExpect.poll(() => backend.turnBodies.length, {timeout: 10000}).toBe(1);
      const body = backend.turnBodies[0] as {readonly question: string; readonly view: {readonly route: string}};
      expect(body.question).toBe("What changed this week?");
      expect(body.view.route).toBe("/");
      // And her typed draft is left as it was.
      await browserExpect(composer(page)).toHaveValue("My own draft question");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("shows that a step is no longer available for an invalid or stale step", async () => {
    // Given next steps outside the catalog, with bad parameters, and naming an entity that is gone.
    const {browser, page, errors} = await openCoPilot(code, "cara", "/", {conversations: one(
      withSteps("t1", 1, "What now?", [step("Approve it", "approve_proposal", {proposal_id: "p1"}),
        step("Compare one", "open_compare", {object_ids: ["a"]}), step("Open the lost one", "open_entity", {object_id: "gone"})]),
    )});
    try {
      for (const label of ["Approve it", "Compare one", "Open the lost one"]) {
        const before = await toastText(page, STALE_STEP).count();
        // When each step is clicked.
        await stepChip(page, NEXT, label).click();
        // Then the stale-step notice shows and the app stays where it was.
        await browserExpect.poll(() => toastText(page, STALE_STEP).count(), {timeout: 5000}).toBeGreaterThan(before);
        expect(currentPath(page)).toBe("/");
      }
      await page.waitForTimeout(500);
      expect(currentPath(page)).toBe("/");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("shows that a proposal step is no longer available and opens nothing when it names an entity or type that is gone", async () => {
    // Given suggestions to propose a link to an entity cara cannot read, a change to one that was deleted and an entity of an unknown type.
    const {browser, page, sent, errors} = await openCoPilot(code, "cara", "/", {
      objects: {tan: {type_id: "person", name: "Tan Wei Ming", label: "Person"}},
      suggestions: () => [step("Link Tan to the hidden one", "propose_link", {source_id: "tan", target_id: "hidden"}),
        step("Change the deleted one", "propose_change", {object_id: "deleted"}),
        step("Add a secret one", "propose_entity", {type_id: "secret_type"})]});
    try {
      for (const label of ["Link Tan to the hidden one", "Change the deleted one", "Add a secret one"]) {
        const before = await toastText(page, STALE_STEP).count();
        // When each step is clicked.
        await stepChip(page, SUGGESTIONS, label).click();
        // Then the stale-step notice shows and no proposal dialog opens.
        await browserExpect.poll(() => toastText(page, STALE_STEP).count(), {timeout: 5000}).toBeGreaterThan(before);
        await page.waitForTimeout(500);
        await browserExpect(page.getByRole("dialog", {name: "Propose a change"})).toHaveCount(0);
        expect(currentPath(page)).toBe("/");
      }
      expect(sent.filter(item => item.path === "/api/proposals")).toEqual([]);
      expect(pageErrors(errors)).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("disables ask chips while a question is in progress", async () => {
    // Given a running turn and an ask and a navigate suggestion.
    const {browser, page, errors} = await openCoPilot(code, "cara", "/", {
      overrides: path => screens(path),
      conversations: one(activeTurn({id: "t1", sequence: 1, question: "Which phones did Tan use?", status: "running"})),
      suggestions: () => [step("Ask who else", "ask", {question: "Who else used them?"}),
        step("Open the review queue", "open_review", {})]});
    try {
      // Then the ask chip is disabled and the navigate chip stays enabled.
      await browserExpect(stepChip(page, SUGGESTIONS, "Ask who else")).toBeDisabled({timeout: 10000});
      await browserExpect(stepChip(page, SUGGESTIONS, "Open the review queue")).toBeEnabled();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);
});
