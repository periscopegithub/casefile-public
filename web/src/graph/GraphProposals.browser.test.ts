import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {proposalPosts} from "../proposals/proposalsTestSupport";
import {bundle} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {
  clickBackground, clickLink, clickNode, currentLocation, graphApi, graphEntry, hook, hoverLink, openGraph, sorted,
  waitSettled,
} from "./graphTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(graphEntry); }, 60000);

const TAN_CANVAS = ["org1", "ph1", "ph2", "tan"];

async function seeded(page: Page, ids: readonly string[]) {
  await browserExpect.poll(async () => sorted((await hook(page)).nodeIds), {timeout: 20000}).toEqual(sorted(ids));
  await waitSettled(page);
}

const proposal = (page: Page) => page.getByRole("dialog", {name: "Propose a change"});
const field = (page: Page, label: string) => proposal(page).getByLabel(label, {exact: true});

describe("graph proposals", () => {
  it("shows the link's source label, date, security and reference on hover", async () => {
    // Given Tan Wei Ming's canvas with the first phone expanded.
    const {browser, page, errors} = await openGraph(code, "/graph?seed=tan,ph1&qa=1");
    try {
      await seeded(page, [...TAN_CANVAS, "leaf1", "som"]);
      // When the surveillance link is hovered.
      await hoverLink(page, "l1");
      // Then the tooltip names the link, its ends, its source label and the seed metadata.
      const tooltip = page.getByRole("tooltip");
      await browserExpect(tooltip).toBeVisible();
      for (const line of ["USES", "Tan Wei Ming → +65 8777 8888", "Source: CNB Surveillance", "Date: 2025-06-10",
        "Security: 4", "Reference: CNB-SUR-2025-0090"]) {
        await browserExpect(tooltip).toContainText(line);
      }
      // When the pointer leaves for the background.
      const box = await page.locator("[data-graph-container]").boundingBox();
      await page.mouse.move((box?.x ?? 0) + 16, (box?.y ?? 0) + (box?.height ?? 0) - 16);
      // Then the tooltip goes.
      await browserExpect(page.getByRole("tooltip")).toHaveCount(0);
      // When a user-created link with only a date is hovered.
      await hoverLink(page, "l7");
      // Then its source label shows and the missing fields read as dashes.
      for (const line of ["Source: Intel unit Singapore APAC (T0003)", "Date: 2026-11-01", "Security: —", "Reference: —"]) {
        await browserExpect(page.getByRole("tooltip")).toContainText(line);
      }
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("opens the retire dialog prefilled from the pinned link card and submits nothing", async () => {
    // Given Tan Wei Ming's canvas.
    const {browser, page, errors, sent} = await openGraph(code, "/graph?seed=tan&qa=1");
    try {
      await seeded(page, TAN_CANVAS);
      // When the surveillance link is clicked.
      await clickLink(page, "l1");
      // Then its details stay pinned with a button to propose retiring it.
      const details = page.getByRole("dialog", {name: "Link details: USES"});
      await browserExpect(details).toBeVisible();
      await browserExpect(details).toContainText("Source: CNB Surveillance");
      await browserExpect(details.getByRole("button", {name: "Close link details"})).toBeVisible();
      // When retiring it is proposed.
      await details.getByRole("button", {name: "Propose retiring this link"}).click();
      // Then the proposal dialog offers Retire link with this link chosen.
      await browserExpect(proposal(page)).toBeVisible();
      await browserExpect(field(page, "Action")).toHaveValue("retire_link");
      await browserExpect(field(page, "Link")).toHaveValue("l1");
      await browserExpect(field(page, "Link").locator("option:checked")).toHaveText("USES · Tan Wei Ming → +65 8777 8888");
      // And nothing is submitted.
      await page.waitForTimeout(300);
      expect(proposalPosts(sent)).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("opens Propose link with both endpoints in selection order", async () => {
    // Given Tan Wei Ming's canvas.
    const {browser, page, errors, sent, log} = await openGraph(code, "/graph?seed=tan&qa=1");
    try {
      await seeded(page, TAN_CANVAS);
      // When Tan and Dragon Shipping are shift-selected in that order and a link is proposed.
      await clickNode(page, "tan", "shift");
      await clickNode(page, "org1", "shift");
      await browserExpect(page.getByText("2 selected", {exact: true})).toBeVisible();
      const read = log.objects.length;
      await page.getByRole("button", {name: "Propose a link between the 2 selected graph nodes"}).click();
      // Then the dialog creates a link from Tan to Dragon Shipping.
      await browserExpect(proposal(page)).toBeVisible();
      await browserExpect(field(page, "Action")).toHaveValue("create_link");
      await browserExpect(proposal(page).getByText("Tan Wei Ming · Person")).toBeVisible();
      await browserExpect(proposal(page).getByText("Dragon Shipping · Organization")).toBeVisible();
      const text = await proposal(page).textContent() ?? "";
      expect(text.indexOf("Tan Wei Ming · Person")).toBeLessThan(text.indexOf("Dragon Shipping · Organization"));
      // And the names come from the canvas, not from another read, and nothing is submitted.
      expect(log.objects.slice(read)).toEqual([]);
      expect(proposalPosts(sent)).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("opens the compare page with the selected ids", async () => {
    // Given Tan Wei Ming and Somchai Rattanakorn on the canvas.
    const {browser, page, errors} = await openGraph(code, "/graph?seed=tan,som&qa=1");
    try {
      await seeded(page, [...TAN_CANVAS, "som"]);
      // When Tan, Somchai and Dragon Shipping are shift-selected and compared.
      for (const id of ["tan", "som", "org1"]) await clickNode(page, id, "shift");
      await browserExpect(page.getByText("3 selected", {exact: true})).toBeVisible();
      // And pair actions are offered only for exactly two.
      await browserExpect(page.getByRole("button", {name: "Propose a link between the 2 selected graph nodes"}))
        .toHaveCount(0);
      await browserExpect(page.getByRole("button", {name: /shortest path between 2 selected/})).toHaveCount(0);
      await page.getByRole("button", {name: "Compare 3 selected graph nodes side by side"}).click();
      // Then the compare page opens in the same tab with the ids in selection order.
      await browserExpect(page.getByRole("heading", {level: 1, name: "Compare stub"})).toBeVisible();
      expect(await currentLocation(page)).toBe("/entities/compare?ids=tan,som,org1");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("caps the selection at ten", async () => {
    // Given eleven entities pinned around the centre of the canvas.
    const extras = Array.from({length: 11}, (_, index) => ({id: `x${String(index + 1).padStart(2, "0")}`,
      type_id: "phone", name: `Extra ${index + 1}`}));
    const ring = {id: "ring", name: "Ring", version: 1, state: {
      nodes: extras.map((extra, index) => ({id: extra.id, x: Math.round(220 * Math.cos(index * 2 * Math.PI / 11)),
        y: Math.round(220 * Math.sin(index * 2 * Math.PI / 11)), pinned: true})),
      viewport: {x: 0, y: 0, zoom: 1}, hidden_types: [], hidden_link_types: [], hidden_ids: []}};
    const api = graphApi({extraObjects: extras, views: [ring]});
    const {browser, page, errors} = await openGraph(code, "/graph?view=ring&qa=1", api);
    try {
      await seeded(page, extras.map(extra => extra.id));
      // When all eleven are shift-clicked.
      for (const extra of extras) await clickNode(page, extra.id, "shift");
      // Then only the first ten are selected.
      await browserExpect.poll(async () => (await hook(page)).selection)
        .toEqual(extras.slice(0, 10).map(extra => extra.id));
      await browserExpect(page.getByText("10 selected", {exact: true})).toBeVisible();
      await browserExpect(page.getByRole("button", {name: "Compare 10 selected graph nodes side by side"})).toBeEnabled();
      // When the background is clicked.
      await clickBackground(page);
      // Then the selection is cleared.
      await browserExpect.poll(async () => (await hook(page)).selection).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);
});
