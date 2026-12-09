import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {changeEvents, EVIDENCE, hypothesesProbe, hypothesisJson, insightsEntry, insightsLocation, openInsights, params,
  reopenInsights, viewProbe} from "../insights/insightsTestSupport";
import type {InsightsState} from "../insights/insightsTestSupport";
import {bundle} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";

let code: Bundle;
beforeAll(async () => { code = await bundle(insightsEntry); }, 60000);

const H1 = hypothesisJson();
const H2 = hypothesisJson({id: "H2", title: "The vessel changed owners", statement: "A shell company in Labuan bought it.",
  supporting: [], contradicting: ["JD-TEXT-t2", "JD-GONE"], status: "supported"});
const state: Partial<InsightsState> = {hypotheses: [H1, H2], evidence: EVIDENCE};
const card = (page: Page, title: string) => page.getByRole("article", {name: `Hypothesis ${title}`, exact: true});
const cards = (page: Page) => page.getByRole("article", {name: /^Hypothesis /});
const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

describe("the hypotheses page", () => {
  it("lists hypotheses with their status and source links", async () => {
    // Given two hypotheses citing source documents, one of which the workspace does not list.
    const {browser, page, errors} = await openInsights(code, "/hypotheses", "ana", {state});
    try {
      // Then the page and each hypothesis show with its id, status and statement.
      await browserExpect(page.getByRole("heading", {level: 1, name: "Hypotheses", exact: true})).toBeVisible();
      await browserExpect(page.getByText("Each hypothesis lists the source documents that support or contradict it.",
        {exact: true})).toBeVisible();
      await browserExpect(cards(page)).toHaveCount(2);
      const first = card(page, "Tan Wei Ming runs the Jurong route");
      await browserExpect(first.getByText("H1 · Under review", {exact: true})).toBeVisible();
      await browserExpect(first.getByRole("heading", {level: 2, name: "Tan Wei Ming runs the Jurong route"})).toBeVisible();
      await browserExpect(first.getByText("The Jurong shipments follow his calls.", {exact: true})).toBeVisible();
      await browserExpect(card(page, "The vessel changed owners").getByText("H2 · Supported", {exact: true})).toBeVisible();
      // And each source links to its document by title, or by id when it has no title.
      await browserExpect(first.getByRole("heading", {level: 3, name: "Supporting sources", exact: true})).toBeVisible();
      await browserExpect(first.getByRole("link", {name: "Open source document Surveillance log 12", exact: true}))
        .toHaveAttribute("href", "/sources/JD-TEXT-t1");
      const second = card(page, "The vessel changed owners");
      await browserExpect(second.getByRole("heading", {level: 3, name: "Contradicting sources", exact: true})).toBeVisible();
      await browserExpect(second.getByRole("link", {name: "Open source document Harbour manifest 3", exact: true}))
        .toHaveAttribute("href", "/sources/JD-TEXT-t2");
      await browserExpect(second.getByRole("link", {name: "Open source document JD-GONE", exact: true}))
        .toHaveAttribute("href", "/sources/JD-GONE");
      // When ana opens a source.
      await first.getByRole("link", {name: "Open source document Surveillance log 12", exact: true}).click();
      // Then the source document opens.
      await browserExpect(page.getByRole("heading", {name: "Source stub", exact: true})).toBeVisible();
      await browserExpect.poll(() => insightsLocation(page)).toBe("/sources/JD-TEXT-t1");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("filters by search and status through the URL", async () => {
    // Given the two hypotheses.
    const {browser, page, errors, log} = await openInsights(code, "/hypotheses", "ana", {state});
    try {
      await browserExpect(cards(page)).toHaveCount(2);
      // When ana searches for jurong.
      await page.getByLabel("Search hypotheses", {exact: true}).fill("jurong");
      // Then the search is in the URL and only the matching hypothesis shows.
      await browserExpect.poll(async () => params(await insightsLocation(page)).get("q")).toBe("jurong");
      await browserExpect(cards(page)).toHaveCount(1);
      await browserExpect(card(page, "Tan Wei Ming runs the Jurong route")).toBeVisible();
      // When she also asks for supported hypotheses.
      await page.getByLabel("Status", {exact: true}).selectOption("supported");
      // Then both filters are in the URL and nothing matches.
      await browserExpect.poll(async () => params(await insightsLocation(page)).get("status")).toBe("supported");
      await browserExpect(page.getByText("No hypotheses match this search.", {exact: true})).toBeVisible();
      await browserExpect(cards(page)).toHaveCount(0);
      // When the status link is opened on its own.
      await reopenInsights(page, "/hypotheses?status=supported", "ana", log);
      // Then the filters are read from the URL.
      await browserExpect(page.getByLabel("Status", {exact: true})).toHaveValue("supported");
      await browserExpect(page.getByLabel("Search hypotheses", {exact: true})).toHaveValue("");
      await browserExpect(cards(page)).toHaveCount(1);
      await browserExpect(card(page, "The vessel changed owners")).toBeVisible();
      // And the status choices are all, then the four statuses.
      expect(await page.getByLabel("Status", {exact: true}).locator("option").allTextContents())
        .toEqual(["All", "Unreviewed", "Under review", "Supported", "Rejected"]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("says no contradicting source is recorded and that this is not proof", async () => {
    // Given one hypothesis without contradicting sources and one without supporting sources.
    let empty = false;
    const {browser, page, errors, log} = await openInsights(code, "/hypotheses", "ana", {state, workspace: current =>
      ({json: {meta: {title: "Ontograph", description: "", synthetic: true, version: current.version}, tasks: [],
        hypotheses: empty ? [] : current.hypotheses, evidence: current.evidence}})});
    try {
      // Then each absence is said, and the missing contradiction is not presented as proof.
      await browserExpect(card(page, "Tan Wei Ming runs the Jurong route")
        .getByText("No contradicting source recorded. This is not proof.", {exact: true})).toBeVisible();
      await browserExpect(card(page, "The vessel changed owners")
        .getByText("No supporting source recorded.", {exact: true})).toBeVisible();
      // When the workspace has no hypotheses.
      empty = true;
      await reopenInsights(page, "/hypotheses", "ana", log);
      // Then the page says so.
      await browserExpect(page.getByText("No hypotheses yet.", {exact: true})).toBeVisible();
      await browserExpect(cards(page)).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("registers the hypotheses view with the search", async () => {
    // Given ana on a hypotheses link with a search.
    const {browser, page, errors, log} = await openInsights(code, "/hypotheses?q=tan", "ana", {state});
    try {
      // Then the view carries the search as its query and no objects.
      await browserExpect.poll(() => viewProbe(page), {timeout: 3000}).toEqual(hypothesesProbe("/hypotheses?q=tan", "tan"));
      // When the plain page is opened.
      await reopenInsights(page, "/hypotheses", "ana", log);
      // Then the view has no query.
      await browserExpect.poll(() => viewProbe(page), {timeout: 3000}).toEqual(hypothesesProbe("/hypotheses", ""));
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("re-reads the list when the workspace changes", async () => {
    // Given one hypothesis, and a workspace change that adds a second one after the page has settled.
    let changed = false;
    const H3 = hypothesisJson({id: "H3", title: "A second courier", statement: "Someone else carries the cash.",
      supporting: [], contradicting: [], status: "unreviewed"});
    const stream = () => new Promise<Reply>(resolve => setTimeout(() => {
      changed = true;
      resolve(changeEvents(["workspace"]));
    }, 4500));
    let streams = 0;
    const {browser, page, errors, log} = await openInsights(code, "/hypotheses", "ana", {
      state: {hypotheses: [H1], evidence: EVIDENCE},
      stream: () => { streams += 1; return streams === 1 ? stream() : new Promise<Reply>(() => undefined); },
      workspace: current => ({json: {meta: {title: "Ontograph", description: "", synthetic: true,
        version: current.version}, tasks: [], hypotheses: changed ? [H1, H3] : [H1], evidence: EVIDENCE}}),
    });
    try {
      await browserExpect(cards(page)).toHaveCount(1);
      const before = log.gets.filter(path => path === "/api/workspace").length;
      // When the change arrives.
      await browserExpect.poll(() => changed, {timeout: 8000}).toBe(true);
      // Then the list is read again and shows the new hypothesis, without a reload.
      await browserExpect(card(page, "A second courier")).toBeVisible({timeout: 5000});
      expect(log.gets.filter(path => path === "/api/workspace").length).toBeGreaterThan(before);
      await sleep(200);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});
