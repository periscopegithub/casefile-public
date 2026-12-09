import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, openPage} from "../test/browserBuild";
import type {Bundle, Sent} from "../test/browserBuild";
import {browserToday, proposalApi, proposalPosts, proposalsEntry, wizardPath} from "./proposalsTestSupport";

const GOOD_QUOTE = "seen using +65 8777 8888";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const tan = {id: "p01", name: "Tan Wei Ming", type_id: "person"};
const phone = {id: "ph1", name: "+65 8777 8888", type_id: "phone"};

let code: Bundle;
beforeAll(async () => { code = await bundle(proposalsEntry); }, 60000);

const wizard = (page: Page) => page.getByRole("dialog", {name: "Add relationship"});
const step = (page: Page, text: string) => wizard(page).getByText(text, {exact: true});
const button = (page: Page, name: string | RegExp) => wizard(page).getByRole("button", {name, exact: typeof name === "string"});
const next = (page: Page) => button(page, "Next");
const search = (page: Page, plural: string) =>
  wizard(page).getByLabel(`Search ${plural}`).or(wizard(page).getByPlaceholder(`Search ${plural}`)).first();
const relationships = (page: Page) => button(page, /^Select relationship /);
const bodies = (sent: readonly Sent[]) => proposalPosts(sent).map(item => item.body as Record<string, unknown>);

async function openWizard(from: unknown, api = proposalApi()) {
  const opened = await openPage(code, api.reply, {path: wizardPath(from), width: 1280, height: 800, colorScheme: "dark"});
  await browserExpect(wizard(opened.page)).toBeVisible();
  return {...opened, log: api.log};
}

async function toRelationshipStep(page: Page, type: string, choose: string) {
  await wizard(page).getByLabel("Target type", {exact: true}).selectOption({label: type});
  await next(page).click();
  await button(page, choose).click();
  await browserExpect(button(page, choose)).toHaveAttribute("aria-pressed", "true");
  await next(page).click();
  await browserExpect(step(page, "Step 3 of 4 — Choose the relationship")).toBeVisible();
}

describe("the add relationship wizard", () => {
  it("walks the four steps and validates each one", async () => {
    // Given the wizard opened from Tan Wei Ming.
    const {browser, page, errors, log} = await openWizard(tan);
    try {
      // Then step 1 asks for a target type and waits for one.
      await browserExpect(step(page, "Step 1 of 4 — Select target type")).toBeVisible();
      const target = wizard(page).getByLabel("Target type", {exact: true});
      await browserExpect(target.locator("option")).toContainText(["Person", "Organization", "Meeting", "Phone", "Text"]);
      await browserExpect(next(page)).toBeDisabled();
      // When Phone is selected and Next clicked.
      await target.selectOption({label: "Phone"});
      await browserExpect(next(page)).toBeEnabled();
      await next(page).click();
      // Then step 2 searches phones at once, ten at a time.
      await browserExpect(step(page, "Step 2 of 4 — Find the entity")).toBeVisible();
      await browserExpect.poll(() => log.queries.length).toBeGreaterThan(0);
      expect(log.queries[0]?.body).toEqual({type_id: "phone", q: "", sort: null, order: "asc", page: 1, per_page: 10});
      await browserExpect(next(page)).toBeDisabled();
      // When "8777" is typed.
      const before = log.queries.length;
      await search(page, "Phones").evaluate(box => box.addEventListener("input", () => {
        box.setAttribute("data-last-key", String(Date.now()));
      }));
      await search(page, "Phones").fill("8777");
      // Then one more query goes out at least 300 ms after the last keystroke.
      await browserExpect.poll(() => log.queries.at(-1)?.body).toMatchObject({type_id: "phone", q: "8777"});
      expect(log.queries.length).toBe(before + 1);
      const lastKey = Number(await search(page, "Phones").getAttribute("data-last-key"));
      expect(lastKey).toBeGreaterThan(0);
      expect((log.queries.at(-1)?.at ?? 0) - lastKey).toBeGreaterThanOrEqual(290);
      // When the matching phone is selected.
      const hit = button(page, "Select +65 8777 8888 (Phone)");
      await hit.click();
      await browserExpect(hit).toHaveAttribute("aria-pressed", "true");
      await next(page).click();
      // Then step 3 offers USES only and waits for it.
      await browserExpect(step(page, "Step 3 of 4 — Choose the relationship")).toBeVisible();
      await browserExpect(relationships(page)).toHaveCount(1);
      await browserExpect(relationships(page)).toContainText("USES");
      await browserExpect(next(page)).toBeDisabled();
      await relationships(page).click();
      await browserExpect(relationships(page)).toHaveAttribute("aria-pressed", "true");
      // And the source date defaults to today.
      const date = wizard(page).getByLabel("Source date", {exact: true});
      await browserExpect(date).toHaveValue(await browserToday(page));
      await browserExpect(next(page)).toBeEnabled();
      // When a later date is entered.
      await date.fill("2999-01-01");
      // Then the server's sentence shows and Next is disabled.
      await browserExpect(wizard(page).getByRole("alert").filter({hasText: "The source date can't be in the future"}))
        .toBeVisible();
      await browserExpect(next(page)).toBeDisabled();
      // When an earlier date is entered and Next clicked.
      await date.fill("2026-11-01");
      await next(page).click();
      // Then step 4 confirms the link from Tan Wei Ming to the phone, with the date and no proof.
      await browserExpect(step(page, "Step 4 of 4 — Confirm")).toBeVisible();
      await browserExpect(wizard(page).getByText("Tan Wei Ming —[USES]→ +65 8777 8888")).toBeVisible();
      await browserExpect(wizard(page).getByText("Source date: 2026-11-01")).toBeVisible();
      await browserExpect(wizard(page).getByText("Proof: none")).toBeVisible();
      await browserExpect(button(page, "Confirm")).toBeEnabled();
      // When Back is clicked through every step.
      await button(page, "Back").click();
      // Then every choice is kept.
      await browserExpect(relationships(page)).toHaveAttribute("aria-pressed", "true");
      await browserExpect(wizard(page).getByLabel("Source date", {exact: true})).toHaveValue("2026-11-01");
      await button(page, "Back").click();
      await browserExpect(button(page, "Select +65 8777 8888 (Phone)")).toHaveAttribute("aria-pressed", "true");
      await button(page, "Back").click();
      await browserExpect(wizard(page).getByLabel("Target type", {exact: true})).toHaveValue("phone");
      await browserExpect(button(page, "Back")).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("blocks the relationship step on a quote that isn't in the document", async () => {
    // Given the relationship step from Tan Wei Ming to his phone with USES chosen.
    const {browser, page, errors} = await openWizard(tan);
    try {
      await toRelationshipStep(page, "Phone", "Select +65 8777 8888 (Phone)");
      await relationships(page).click();
      // When proof with a quote that is not in the surveillance log is attached.
      await button(page, "Attach proof").click();
      await button(page, "Choose Surveillance log 12").click();
      await wizard(page).getByLabel("Quote", {exact: true}).fill("this sentence is not there");
      // Then the wizard says so and cannot go on.
      await browserExpect(wizard(page).getByRole("alert").filter({hasText: "That passage isn't in the document."}))
        .toBeVisible();
      await browserExpect(next(page)).toBeDisabled();
      await browserExpect(page.locator("button:not([disabled])", {hasText: /^Confirm$/})).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("sends create_link with the source date and the proof, and shows the toast", async () => {
    // Given the relationship step from Tan Wei Ming to his phone.
    const {browser, page, errors, sent} = await openWizard(tan);
    try {
      await toRelationshipStep(page, "Phone", "Select +65 8777 8888 (Phone)");
      await relationships(page).click();
      await wizard(page).getByLabel("Source date", {exact: true}).fill("2026-11-01");
      // When proof with the exact passage is attached.
      await button(page, "Attach proof").click();
      await button(page, "Choose Surveillance log 12").click();
      await wizard(page).getByLabel("Quote", {exact: true}).fill(GOOD_QUOTE);
      await next(page).click();
      // Then the confirm step names the proof.
      await browserExpect(wizard(page).getByText(`Proof: Surveillance log 12 — “${GOOD_QUOTE}”`)).toBeVisible();
      // When Confirm is clicked.
      expect(proposalPosts(sent)).toEqual([]);
      await button(page, "Confirm").click();
      // Then one create_link proposal is sent with the source date and the proof, and no Team.
      await browserExpect.poll(() => proposalPosts(sent).length).toBe(1);
      const [body] = bodies(sent);
      expect(body).toStrictEqual({title: "Tan Wei Ming USES +65 8777 8888", action: "create_link", action_version: null,
        parameters: {link_type: "uses", source: "p01", target: "ph1"}, evidence_ids: ["JD-TEXT-t1"], quote: GOOD_QUOTE,
        source_date: "2026-11-01", expected_version: 7, idempotency_key: expect.stringMatching(UUID)});
      expect(body).not.toHaveProperty("proposer_team_id");
      // And the toast links to My proposals, and the wizard is closed.
      await browserExpect(page.getByText("Proposal sent for approval")).toBeVisible();
      await browserExpect(page.getByRole("link", {name: "View my proposals"})).toHaveAttribute("href", "/review?tab=mine");
      await browserExpect(wizard(page)).toHaveCount(0);
      await browserExpect(page.locator("#closed")).toHaveText("1");
      await browserExpect(page.locator("#submitted")).toHaveText("prop-1");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("offers no relationship when no type links the pair", async () => {
    // Given the wizard from Tan Wei Ming with a text as the target.
    const {browser, page, errors, log} = await openWizard(tan);
    try {
      await toRelationshipStep(page, "Text", "Select Surveillance log 12 (Text)");
      expect(log.queries[0]?.body).toMatchObject({type_id: "text"});
      // Then no relationship is offered and the wizard cannot go on.
      await browserExpect(wizard(page).getByText("No relationship type links Person and Text.")).toBeVisible();
      await browserExpect(relationships(page)).toHaveCount(0);
      await browserExpect(next(page)).toBeDisabled();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("uses the reverse direction when only the other way is allowed", async () => {
    // Given the wizard opened from the phone with a person as the target.
    const {browser, page, errors, log, sent} = await openWizard(phone);
    try {
      await toRelationshipStep(page, "Person", "Select Tan Wei Ming (Person)");
      expect(log.queries[0]?.body).toMatchObject({type_id: "person", q: ""});
      // Then USES is offered, from the person to the phone.
      await browserExpect(relationships(page)).toHaveCount(1);
      await browserExpect(relationships(page)).toContainText("USES");
      await relationships(page).click();
      await next(page).click();
      // And the confirm line reads from Tan Wei Ming to the phone.
      await browserExpect(wizard(page).getByText("Tan Wei Ming —[USES]→ +65 8777 8888")).toBeVisible();
      // When Confirm is clicked.
      await button(page, "Confirm").click();
      // Then the person is the source and the phone the target.
      await browserExpect.poll(() => proposalPosts(sent).length).toBe(1);
      expect(bodies(sent)[0]).toMatchObject({title: "Tan Wei Ming USES +65 8777 8888", action: "create_link",
        parameters: {link_type: "uses", source: "p01", target: "ph1"}, evidence_ids: []});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});
