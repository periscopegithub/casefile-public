import {expect as browserExpect, type Request} from "@playwright/test";
import {beforeAll, expect, it} from "vitest";
import {completedTurn, composer, conversation, copilotBundle, currentPath, openCoPilot} from "../copilot/copilotTestSupport";
import {graphApi} from "../graph/graphTestSupport";
import {signIn, tokens} from "../shell/shellTestSupport";
import type {Bundle, Reply} from "../test/browserBuild";
import type {ChatTurn} from "./chatContracts";

let code: Bundle;
beforeAll(async () => { code = await copilotBundle(); }, 120000);

const source = {id: "E1", title: "Synthetic ledger", kind: "text", content: "Before\nExact quoted passage\nAfter", occurred_at: "2026-10-01T08:00:00Z",
  locator: "line 2", version: 1, sha256: "a".repeat(64), file_sha256: "b".repeat(64), entity_ids: [], data_source_id: "seed-ledger", source_label: ""};
const tan = {id: "tan", name: "Tan Wei Ming"};
function answered(): ChatTurn {
  const base = completedTurn({id: "t1", sequence: 1, question: "Locate the ledger", mode: "evidence_search",
    selected: [tan], related: [tan], result: {summary: "Source excerpt", abstained: false, alternatives: [], gaps: [], next_steps: [],
      findings: [{statement: "Recorded statement", kind: "source_assertion", citations: [{evidence_id: "E1", locator: "line 2", quote: "Exact quoted passage"}]}]}});
  return {...base, run: {...base.run, steps: [{tool: "search_evidence", summary: "Found recorded evidence", evidence_ids: ["E1", "UNCITED"]}]}};
}
const day = "2026-11-25T09:00:00Z";
const conversations = [
  {conversation: conversation("c1", "Source review", day), turns: [answered()], last_sequence: 1},
  {conversation: conversation("c2", "Second conversation", day), turns: [answered()], last_sequence: 1},
];

function replies() {
  const graph = graphApi();
  return (path: string, request: Request): Reply | Promise<Reply> | undefined => {
    if (path === "/api/sources/E1") return {json: source};
    return path.startsWith("/api/objects/") || path === "/api/proposals" ? undefined : graph.reply(path, request);
  };
}

async function mount({draft = ""}: {readonly draft?: string} = {}) {
  const opened = await openCoPilot(code, "cara", "/", {conversations, overrides: replies(),
    objects: {tan: {type_id: "person", name: tan.name, label: "Person"}}});
  const {page, pane} = opened;
  await browserExpect(pane.getByRole("feed").locator(":scope > article")).toHaveCount(1, {timeout: 10000});
  if (draft) await composer(page).fill(draft);
  await pane.getByRole("button", {name: /^Reference 1 · Evidence · line 2/}).click();
  const sources = page.getByRole("complementary", {name: "Source pane", exact: true});
  await browserExpect(sources).toBeVisible();
  return {...opened, sources, close: async () => { await opened.browser.close(); expect(opened.errors).toEqual([]); }};
}

it("inspects the stored evidence-search step in a source tab without inventing metadata", async () => {
  // Given a citation open in the source pane.
  const {page, pane, sources, close} = await mount();
  try {
    // When the source pane is hidden and the recorded search step is inspected.
    await sources.getByRole("button", {name: "Hide sources"}).click();
    await pane.getByText("Recorded steps (1)", {exact: true}).click();
    await pane.getByText("search_evidence · Found recorded evidence", {exact: true}).click();
    await pane.getByRole("button", {name: "Inspect step 1", exact: true}).click();
    // Then its tab shows what was recorded and counts the uncited reference without naming it.
    await browserExpect(sources.getByRole("heading", {name: "Recorded evidence-search step"})).toBeVisible();
    await browserExpect(sources).toContainText("Found recorded evidence");
    await browserExpect(sources).toContainText("Exact quoted passage");
    await browserExpect(sources).toContainText("1 uncited reference");
    await browserExpect(sources).not.toContainText("UNCITED");
    await browserExpect(sources).not.toContainText("analytical-tools-v");
    expect(page.url()).toMatch(/\/$/);
  } finally { await close(); }
}, 60000);

it("keeps citation tabs, draft and screen layout while the Conversations overlay covers the source pane and Show in graph hides it", async () => {
  // Given an unsent draft, then a citation open in the source pane beside an entity tab.
  const {page, pane, sources, close} = await mount({draft: "Keep this unsent draft"});
  try {
    await browserExpect(sources.locator("mark")).toHaveText("Exact quoted passage");
    await sources.getByRole("button", {name: "Hide sources"}).click();
    await pane.getByRole("button", {name: `Inspect object: ${tan.name}`, exact: true}).click();
    await browserExpect(sources.getByRole("tab")).toHaveCount(2);
    const main = page.getByRole("main");
    const before = await main.boundingBox();
    // When the Conversations overlay opens and closes with Escape.
    await pane.getByRole("button", {name: "Conversations", exact: true}).click();
    // Then it covers the source pane while open, and the source pane returns after.
    await browserExpect(sources).toBeHidden();
    await pane.getByLabel("Search conversations").press("Escape");
    await browserExpect(sources).toBeVisible();
    // When the entity tab's Show in graph is clicked.
    await sources.getByRole("button", {name: "Show in graph", exact: true}).click();
    // Then the source pane hides, the graph opens on the entity, and the draft stays.
    await browserExpect(sources).toBeHidden();
    await browserExpect.poll(() => currentPath(page)).toBe("/graph?seed=tan");
    await browserExpect(composer(page)).toHaveValue("Keep this unsent draft");
    // And the tabs come back on request, without moving the screen.
    await pane.getByRole("button", {name: "Open source tabs", exact: true}).click();
    await browserExpect(sources).toBeVisible();
    await browserExpect(sources.getByRole("tab")).toHaveCount(2);
    expect(await main.boundingBox()).toEqual(before);
  } finally { await close(); }
}, 60000);

it("restores only the selected conversation tabs and isolates accounts", async () => {
  // Given a citation open in the first conversation's source pane.
  const {page, pane, sources, close} = await mount();
  try {
    const reopen = pane.getByRole("button", {name: "Open source tabs", exact: true});
    const shown = async () => {
      await browserExpect(reopen).toHaveText("Sources (1)");
      if (await sources.isHidden()) await reopen.click();
      await browserExpect(sources).toBeVisible();
      await browserExpect(sources.locator("mark")).toHaveText("Exact quoted passage");
    };
    const open = async (title: string) => {
      await pane.getByRole("button", {name: "Conversations", exact: true}).click();
      await pane.getByRole("button", {name: `Open conversation ${title}`, exact: true}).click();
      await browserExpect(pane.getByRole("heading", {level: 3, name: title, exact: true})).toBeVisible();
    };
    // When the second conversation is opened.
    await open("Second conversation");
    // Then it has no source tabs.
    await browserExpect(reopen).toHaveCount(0);
    // When the first conversation is opened again, and the page is reloaded.
    await open("Source review");
    await shown();
    await page.reload();
    await signIn(page, tokens.cara);
    // Then its tabs are restored.
    await shown();
    // When another account signs in on the same page.
    await page.reload();
    await signIn(page, tokens.ana);
    await browserExpect(pane.getByRole("heading", {level: 3, name: "Source review", exact: true})).toBeVisible();
    // Then it sees none of them.
    await browserExpect(reopen).toHaveCount(0);
    await browserExpect(sources).toBeHidden();
  } finally { await close(); }
}, 60000);

it("keeps the source tabs and draft after a task proposal and shows its sent notice", async () => {
  // Given an unsent draft and a citation open in the source pane.
  const {page, pane, sources, proposalLog, close} = await mount({draft: "Draft stays here"});
  try {
    await sources.getByRole("button", {name: "Hide sources"}).click();
    // When a task is drafted from the answer's sources and submitted.
    await pane.getByRole("button", {name: "Draft task from these sources", exact: true}).click();
    const dialog = page.getByRole("dialog", {name: "Propose a change"});
    await dialog.getByLabel("Title", {exact: true}).fill("Check the ledger passage");
    await dialog.getByRole("button", {name: "Submit for approval", exact: true}).click();
    // Then the proposal is sent once and its notice links to the proposals.
    await browserExpect.poll(() => proposalLog.proposals.length).toBe(1);
    await browserExpect(dialog).toHaveCount(0);
    await browserExpect(page.getByText("Proposal sent for approval", {exact: true})).toBeVisible();
    await browserExpect(page.getByRole("link", {name: "View my proposals", exact: true})).toHaveAttribute("href", "/review?tab=mine");
    // And the draft and the source tab are kept.
    await browserExpect(composer(page)).toHaveValue("Draft stays here");
    await pane.getByRole("button", {name: "Open source tabs", exact: true}).click();
    await browserExpect(sources).toBeVisible();
    await browserExpect(sources.locator("mark")).toHaveText("Exact quoted passage");
  } finally { await close(); }
}, 60000);
