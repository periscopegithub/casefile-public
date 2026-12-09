import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {settle} from "../shell/shellTestSupport";
import {bundle, openPage, origin} from "../test/browserBuild";
import type {Bundle, Reply, Sent} from "../test/browserBuild";
import {changeDraft, linkDraft, pinDraft, retireDraft, taskDraft} from "./proposalDraft";
import type {PinCandidate, ProposalDraft} from "./proposalDraft";
import {
  browserToday, currentLocation, dialogPath, proposalApi, proposalPosts, proposalsEntry,
} from "./proposalsTestSupport";

const FUTURE = "The source date can't be in the future";
const NO_DATE = "Enter the source date.";
const NOT_FOUND = "That passage isn't in the document.";
const GOOD_QUOTE = "seen using +65 8777 8888";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

const tan = {id: "p01", name: "Tan Wei Ming", type_id: "person"};
const phone = {id: "ph1", name: "+65 8777 8888", type_id: "phone"};
const pin: PinCandidate = {object_id: "p01", object_name: "Tan Wei Ming", object_version: 3, property: "nationality",
  property_label: "Nationality", assertion_id: "a-nat-3", text: "Malaysian", source: "CNB Surveillance",
  source_date: "2022-01-01", evidence_id: "JD-TEXT-t1"};
const shippingCard = {object: {id: "o1", type_id: "organization", name: "Dragon Shipping", properties: {}},
  definition: {properties: []}, links: [], link_types: [], source_labels: {}};

let code: Bundle;
beforeAll(async () => { code = await bundle(proposalsEntry); }, 60000);

const dialog = (page: Page) => page.getByRole("dialog", {name: "Propose a change"});
const submit = (page: Page) => dialog(page).getByRole("button", {name: "Submit for approval"});
const field = (page: Page, label: string) => dialog(page).getByLabel(label, {exact: true});
const options = (page: Page, label: string) => field(page, label).locator("option");
const alert = (page: Page, text: string) => dialog(page).getByRole("alert").filter({hasText: text});
const bodies = (sent: readonly Sent[]) => proposalPosts(sent).map(item => item.body as Record<string, unknown>);

async function openDialog(draft: ProposalDraft, api = proposalApi()) {
  const opened = await openPage(code, api.reply, {path: dialogPath(draft), width: 1280, height: 800, colorScheme: "dark"});
  await browserExpect(dialog(opened.page)).toBeVisible();
  return {...opened, log: api.log};
}

async function reopen(page: Page, draft: ProposalDraft) {
  await page.goto(`${origin}${dialogPath(draft)}`);
  await browserExpect(dialog(page)).toBeVisible();
}

async function attachSurveillanceLog(page: Page) {
  await dialog(page).getByRole("button", {name: "Attach proof"}).click();
  await dialog(page).getByRole("button", {name: "Choose Surveillance log 12"}).click();
  await browserExpect(dialog(page).getByText("Document: Surveillance log 12 (CNB Surveillance)")).toBeVisible();
}

describe("the proposal dialog", () => {
  it("offers only the action types of the entry and the drafted entity's type", async () => {
    // Given a change drafted for a phone.
    const {browser, page, errors} = await openDialog(changeDraft(phone));
    try {
      // Then the Action select offers the types with a slot for a phone, the custom one marked.
      await browserExpect(options(page, "Action")).toHaveText(["Merge records", "Unmerge record", "Create link",
        "Cite meeting (custom)"]);
      // When a link retirement is drafted.
      await reopen(page, retireDraft({id: "l1", label: "USES", sourceName: "Tan Wei Ming", targetName: "+65 8777 8888"}));
      // Then Retire link is the only choice.
      await browserExpect(options(page, "Action")).toHaveText(["Retire link"]);
      await browserExpect(field(page, "Action")).toHaveValue("retire_link");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("defaults the source date to today and refuses a later date with the server's sentence", async () => {
    // Given a link from Tan Wei Ming to his phone.
    const {browser, page, errors} = await openDialog(linkDraft(tan, phone, "uses"));
    try {
      const today = await browserToday(page);
      const date = field(page, "Source date");
      // Then the source date defaults to today and cannot go past it.
      await browserExpect(date).toHaveValue(today);
      await browserExpect(date).toHaveAttribute("max", today);
      await field(page, "Title").fill("Tan Wei Ming uses the Geylang phone");
      await browserExpect(submit(page)).toBeEnabled();
      // When a later date is entered.
      await date.fill("2999-01-01");
      // Then the server's sentence shows and submit is disabled.
      await browserExpect(alert(page, FUTURE)).toBeVisible();
      await browserExpect(submit(page)).toBeDisabled();
      // When the date is cleared.
      await date.fill("");
      // Then it asks for a date and submit stays disabled.
      await browserExpect(dialog(page).getByText(NO_DATE)).toBeVisible();
      await browserExpect(submit(page)).toBeDisabled();
      // When today is entered again.
      await date.fill(today);
      // Then submit is enabled again.
      await browserExpect(submit(page)).toBeEnabled();
      await browserExpect(dialog(page).getByText(FUTURE)).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("attaches proof from the source documents and checks the quote live", async () => {
    // Given a titled link proposal.
    const {browser, page, errors, log, requests} = await openDialog(linkDraft(tan, phone, "uses"));
    try {
      await field(page, "Title").fill("Tan Wei Ming uses the Geylang phone");
      // When Attach proof is clicked.
      await dialog(page).getByRole("button", {name: "Attach proof"}).click();
      // Then the first page of documents loads at once.
      await browserExpect.poll(() => log.sourceSearches).toEqual([""]);
      expect(requests.some(url => url.includes("/api/sources?") && url.includes("per_page=10"))).toBe(true);
      await browserExpect(dialog(page).getByRole("list", {name: "Documents"}).getByRole("button")).toHaveCount(2);
      // When a search is typed.
      await field(page, "Search documents").fill("Surveillance");
      // Then the documents are searched by it.
      await browserExpect.poll(() => log.sourceSearches.at(-1)).toBe("Surveillance");
      await browserExpect(dialog(page).getByRole("list", {name: "Documents"}).getByRole("button")).toHaveCount(1);
      // When the surveillance log is chosen.
      await dialog(page).getByRole("button", {name: "Choose Surveillance log 12"}).click();
      // Then its text loads for the quote check.
      await browserExpect.poll(() => log.documents).toEqual(["JD-TEXT-t1"]);
      await browserExpect(dialog(page).getByText("Document: Surveillance log 12 (CNB Surveillance)")).toBeVisible();
      await browserExpect(dialog(page).locator('pre[aria-label="Document text"]'))
        .toHaveText("Tan Wei Ming was seen using +65 8777 8888 at the Geylang stash house.");
      // When a quote that is not in the document is typed.
      const quote = field(page, "Quote");
      await quote.fill("this sentence is not there");
      // Then the dialog says so and refuses to submit.
      await browserExpect(alert(page, NOT_FOUND)).toBeVisible();
      await browserExpect(quote).toHaveAttribute("aria-invalid", "true");
      await browserExpect(submit(page)).toBeDisabled();
      // When the exact passage is typed.
      await quote.fill(GOOD_QUOTE);
      // Then the alert goes and submit is enabled.
      await browserExpect(dialog(page).getByText(NOT_FOUND)).toHaveCount(0);
      await browserExpect(quote).not.toHaveAttribute("aria-invalid", "true");
      await browserExpect(submit(page)).toBeEnabled();
      // When the proof is removed.
      await dialog(page).getByRole("button", {name: "Remove proof"}).click();
      // Then the section closes back to Attach proof.
      await browserExpect(dialog(page).getByRole("button", {name: "Attach proof"})).toBeVisible();
      await browserExpect(field(page, "Quote")).toHaveCount(0);
      await browserExpect(submit(page)).toBeEnabled();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("submits source_date and no proposer_team_id, then says Proposal sent for approval with a link to My proposals", async () => {
    // Given a titled link proposal with good proof.
    const {browser, page, errors, sent} = await openDialog(linkDraft(tan, phone, "uses"));
    try {
      const today = await browserToday(page);
      await field(page, "Title").fill("Tan Wei Ming uses the Geylang phone");
      await attachSurveillanceLog(page);
      await field(page, "Quote").fill(GOOD_QUOTE);
      // When it is submitted.
      await submit(page).click();
      // Then exactly one proposal is sent, with the source date and without any Team.
      await browserExpect.poll(() => proposalPosts(sent).length).toBe(1);
      const [body] = bodies(sent);
      expect(body).toStrictEqual({title: "Tan Wei Ming uses the Geylang phone", action: "create_link", action_version: null,
        parameters: {link_type: "uses", source: "p01", target: "ph1"}, evidence_ids: ["JD-TEXT-t1"], quote: GOOD_QUOTE,
        source_date: today, expected_version: 7, idempotency_key: expect.stringMatching(UUID)});
      expect(body).not.toHaveProperty("proposer_team_id");
      // And a toast says it was sent, with a link to My proposals.
      await browserExpect(page.getByText("Proposal sent for approval")).toBeVisible();
      const link = page.getByRole("link", {name: "View my proposals"});
      await browserExpect(link).toHaveAttribute("href", "/review?tab=mine");
      // And the dialog closed once, reporting the receipt.
      await browserExpect(dialog(page)).toHaveCount(0);
      await browserExpect(page.locator("#closed")).toHaveText("1");
      await browserExpect(page.locator("#submitted")).toHaveText("prop-1");
      // When the link is clicked.
      await link.click();
      // Then My proposals opens inside the app.
      await browserExpect(page.getByRole("heading", {level: 1, name: "Review stub"})).toBeVisible();
      expect(await currentLocation(page)).toBe("/review?tab=mine");
      expect(proposalPosts(sent)).toHaveLength(1);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("never submits without a click", async () => {
    // Given a fully prefilled, valid link proposal.
    const {browser, page, errors, sent} = await openDialog({...linkDraft(tan, phone, "uses"),
      title: "Tan Wei Ming uses the Geylang phone"});
    try {
      await browserExpect(submit(page)).toBeEnabled();
      // When Enter is pressed in the title, the document search and the quote.
      await field(page, "Title").press("Enter");
      await dialog(page).getByRole("button", {name: "Attach proof"}).click();
      await field(page, "Search documents").press("Enter");
      await dialog(page).getByRole("button", {name: "Choose Surveillance log 12"}).click();
      await field(page, "Quote").fill(GOOD_QUOTE);
      await field(page, "Quote").press("Enter");
      await settle(page, 500);
      // Then nothing is sent and the dialog stays open.
      expect(proposalPosts(sent)).toEqual([]);
      await browserExpect(dialog(page)).toBeVisible();
      // When a retirement with its reason is drafted and Enter is pressed in the reason.
      await reopen(page, retireDraft({id: "l1", label: "USES", sourceName: "Tan Wei Ming", targetName: "+65 8777 8888"}));
      await field(page, "Reason").fill("Wrong handset");
      await browserExpect(submit(page)).toBeEnabled();
      await field(page, "Reason").press("Enter");
      await settle(page, 500);
      // Then still nothing is sent.
      expect(proposalPosts(sent)).toEqual([]);
      await browserExpect(dialog(page)).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the server's refusal and keeps the same idempotency key", async () => {
    // Given a server that refuses the first proposal.
    let calls = 0;
    const refused: Reply = {status: 422, json: {detail: "The quote must appear in the first cited source"}};
    const api = proposalApi({proposal: body => {
      calls += 1;
      return calls === 1 ? refused : {json: {id: "prop-2", status: "pending", proposer_team_id: "T0003",
        title: body.title}};
    }});
    const {browser, page, errors, sent} = await openDialog(taskDraft("Check the Geylang lease"), api);
    try {
      // When the task is submitted.
      await submit(page).click();
      // Then the refusal shows in the dialog, which stays open.
      await browserExpect(alert(page, "The quote must appear in the first cited source")).toBeVisible();
      await browserExpect(dialog(page)).toBeVisible();
      // When it is submitted again.
      await submit(page).click();
      // Then the retry carries the same idempotency key and the dialog closes.
      await browserExpect.poll(() => proposalPosts(sent).length).toBe(2);
      const [first, second] = bodies(sent);
      expect(first?.["idempotency_key"]).toEqual(expect.stringMatching(UUID));
      expect(second?.["idempotency_key"]).toBe(first?.["idempotency_key"]);
      expect(second).toStrictEqual(first);
      await browserExpect(dialog(page)).toHaveCount(0);
      await browserExpect(page.locator("#submitted")).toHaveText("prop-2");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("opens a pin draft without action choice, source date or proof", async () => {
    // Given a pin of the Malaysian nationality candidate.
    const {browser, page, errors, requests} = await openDialog(pinDraft(pin));
    try {
      // Then the proposed value shows without an action choice, a source date or proof.
      const value = dialog(page).locator('dl[aria-label="Proposed value"]');
      await browserExpect(value.locator("dd")).toHaveText(["Nationality", "Malaysian", "CNB Surveillance", "2022-01-01"]);
      await browserExpect(field(page, "Title")).toHaveValue("Use “Malaysian” for Nationality");
      await browserExpect(field(page, "Action")).toHaveCount(0);
      await browserExpect(dialog(page).locator('input[type="date"]')).toHaveCount(0);
      await browserExpect(dialog(page).getByRole("button", {name: "Attach proof"})).toHaveCount(0);
      // When a reason long enough is typed.
      const reason = field(page, "Reason");
      await reason.fill("CNB record is newer");
      // Then submit is enabled.
      await browserExpect(submit(page)).toBeEnabled();
      // When the reason is cut to two characters.
      await reason.fill("ok");
      // Then submit is disabled.
      await browserExpect(submit(page)).toBeDisabled();
      // And the action types were never requested.
      expect(requests.filter(url => new URL(url).pathname === "/api/action-types")).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("prefills an assistant answer's passage and names its turn", async () => {
    // Given a task drafted from an assistant answer that quotes the surveillance log.
    const draft: ProposalDraft = {action: "create_task", title: "",
      proof: {evidence_id: "JD-TEXT-t1", quote: "at the Geylang stash house"},
      origin: {kind: "assistant", conversation_id: "conversation-7", turn_id: "turn-9", sequence: 2}};
    const {browser, page, errors, sent, log} = await openDialog(draft);
    try {
      // Then the dialog names the turn once and never shows the ids.
      await browserExpect(dialog(page).getByText("From assistant answer · Turn 2")).toHaveCount(1);
      const text = await dialog(page).textContent() ?? "";
      expect(text).not.toContain("conversation-7");
      expect(text).not.toContain("turn-9");
      // And the quoted document is loaded with the passage prefilled.
      await browserExpect(dialog(page).getByText("Document: Surveillance log 12 (CNB Surveillance)")).toBeVisible();
      expect(log.documents).toEqual(["JD-TEXT-t1"]);
      await browserExpect(field(page, "Quote")).toHaveValue("at the Geylang stash house");
      // And the title is empty and required.
      await browserExpect(field(page, "Title")).toHaveValue("");
      await browserExpect(submit(page)).toBeDisabled();
      // When a title is typed and the task is submitted.
      await field(page, "Title").fill("Follow up the stash house");
      await submit(page).click();
      // Then the proposal carries the origin without its sequence, the proof, and no source date.
      await browserExpect.poll(() => proposalPosts(sent).length).toBe(1);
      expect(bodies(sent)[0]).toStrictEqual({title: "Follow up the stash house", action: "create_task", action_version: null,
        parameters: {}, evidence_ids: ["JD-TEXT-t1"], quote: "at the Geylang stash house",
        origin: {kind: "assistant", conversation_id: "conversation-7", turn_id: "turn-9"}, expected_version: 7,
        idempotency_key: expect.stringMatching(UUID)});
      // When the drafted document cannot be found.
      await reopen(page, {...draft, proof: {evidence_id: "JD-TEXT-zz", quote: "at the Geylang stash house"}});
      // Then the dialog says so and the proof stays incomplete.
      await browserExpect(alert(page, "That document could not be found.")).toBeVisible();
      await field(page, "Title").fill("Follow up the stash house");
      await browserExpect(submit(page)).toBeDisabled();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("picks entities, filters link types by the endpoints and swaps", async () => {
    // Given a change drafted for Tan Wei Ming and a server that knows Dragon Shipping.
    const api = proposalApi({objects: id => id === "o1" ? {json: shippingCard} : undefined});
    const {browser, page, errors, log, requests} = await openDialog(changeDraft(tan), api);
    try {
      // When Create link is chosen.
      await browserExpect(options(page, "Action")).toContainText(["Create link"]);
      await field(page, "Action").selectOption({label: "Create link"});
      // Then From holds Tan Wei Ming.
      await browserExpect(dialog(page).getByText("Tan Wei Ming · Person")).toBeVisible();
      await browserExpect(dialog(page).getByRole("button", {name: "Change From"})).toBeVisible();
      // When "+65" is searched for To and the first phone is chosen.
      await field(page, "Search for To").fill("+65");
      await browserExpect.poll(() => log.searches).toContain("+65");
      expect(requests.some(url => url.endsWith("/api/entities/search?q=%2B65"))).toBe(true);
      await dialog(page).getByRole("button", {name: "Choose +65 8777 8888 (Phone)"}).click();
      // Then only USES links a person to a phone.
      await browserExpect(options(page, "Relationship")).toHaveText(["Choose relationship", "USES"]);
      // When To is changed to Dragon Shipping.
      await dialog(page).getByRole("button", {name: "Change To"}).click();
      await field(page, "Search for To").fill("Dragon");
      await dialog(page).getByRole("button", {name: "Choose Dragon Shipping (Organization)"}).click();
      // Then OWNS and Employed are offered.
      await browserExpect(options(page, "Relationship")).toHaveText(["Choose relationship", "OWNS", "Employed"]);
      // When To is the phone again and From and To are swapped.
      await dialog(page).getByRole("button", {name: "Change To"}).click();
      await field(page, "Search for To").fill("+65");
      await dialog(page).getByRole("button", {name: "Choose +65 8777 8888 (Phone)"}).click();
      await browserExpect(options(page, "Relationship")).toHaveText(["Choose relationship", "USES"]);
      const swap = dialog(page).getByRole("button", {name: "Swap From and To"});
      await swap.click();
      // Then From is the phone, To is Tan Wei Ming, and no relationship allows that pair.
      await browserExpect.poll(async () => {
        const text = await dialog(page).textContent() ?? "";
        return text.indexOf("+65 8777 8888 · Phone") < text.indexOf("Tan Wei Ming · Person");
      }).toBe(true);
      await browserExpect(options(page, "Relationship")).toHaveText(["Choose relationship"]);
      await browserExpect(dialog(page).getByText("No relationship allows Phone → Person. Swap the two entities or choose others."))
        .toBeVisible();
      // When they are swapped back.
      await swap.click();
      // Then USES is offered again.
      await browserExpect(options(page, "Relationship")).toHaveText(["Choose relationship", "USES"]);
      await browserExpect.poll(async () => {
        const text = await dialog(page).textContent() ?? "";
        return text.indexOf("Tan Wei Ming · Person") < text.indexOf("+65 8777 8888 · Phone");
      }).toBe(true);
      // When a change is drafted with an id only.
      await reopen(page, changeDraft({id: "o1"}));
      // Then the entity is resolved once by its id.
      await browserExpect(dialog(page).getByText("Dragon Shipping · Organization")).toBeVisible();
      expect(requests.filter(url => new URL(url).pathname === "/api/objects/o1")).toHaveLength(1);
      // When the drafted id cannot be found.
      await reopen(page, changeDraft({id: "zz"}));
      // Then the dialog says so.
      await browserExpect(dialog(page).getByText("One of the drafted entities could not be found.")).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("offers a required proof for a type that needs one", async () => {
    // Given a change drafted for Tan Wei Ming.
    const {browser, page, errors, sent} = await openDialog(changeDraft(tan));
    try {
      // When Cite meeting, which needs a quoted source, is chosen.
      await browserExpect(options(page, "Action")).toContainText(["Cite meeting (custom)"]);
      await field(page, "Action").selectOption({label: "Cite meeting (custom)"});
      await field(page, "Title").fill("Meeting at the stash house");
      // Then the proof section is open and required, and submit waits for it.
      await browserExpect(dialog(page).getByText("Proof (required)", {exact: true})).toBeVisible();
      await browserExpect(dialog(page).getByText("This action needs proof: choose a document and quote it.")).toBeVisible();
      await browserExpect(dialog(page).getByRole("button", {name: "Attach proof"})).toHaveCount(0);
      await browserExpect(submit(page)).toBeDisabled();
      // When a document is chosen without a quote.
      await dialog(page).getByRole("button", {name: "Choose Surveillance log 12"}).click();
      // Then it asks for the exact words and submit stays disabled.
      await browserExpect(dialog(page).getByText("Copy the exact words from the document.")).toBeVisible();
      await browserExpect(submit(page)).toBeDisabled();
      // When the exact passage is quoted and the proposal submitted.
      await field(page, "Quote").fill(GOOD_QUOTE);
      await browserExpect(submit(page)).toBeEnabled();
      await submit(page).click();
      // Then the custom type is sent at its active version with the proof and without a source date.
      await browserExpect.poll(() => proposalPosts(sent).length).toBe(1);
      expect(bodies(sent)[0]).toStrictEqual({title: "Meeting at the stash house", action: "cite_meeting", action_version: 2,
        parameters: {target: "p01"}, evidence_ids: ["JD-TEXT-t1"], quote: GOOD_QUOTE, expected_version: 7,
        idempotency_key: expect.stringMatching(UUID)});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});
