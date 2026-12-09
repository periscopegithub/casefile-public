import {describe, expect, it} from "vitest";
import {actionTypeListSchema, sourceDocumentSchema} from "./proposalContracts";
import type {ActionTypeEntry} from "./proposalContracts";
import type {PinCandidate} from "./proposalDraft";
import {
  EMPTY_PROOF, localToday, pinPayload, proofReady, proofStatus, proposalPayload, QUOTE_EMPTY, QUOTE_NOT_FOUND,
  SOURCE_DATE_EMPTY, SOURCE_DATE_FUTURE, sourceDateError,
} from "./proposalPayload";
import type {ProofState} from "./proposalPayload";
import {builtinEntries, customEntries, documents} from "./proposalsTestSupport";

const entries: ActionTypeEntry[] = actionTypeListSchema.parse([...builtinEntries as unknown[], ...customEntries as unknown[]]);
const entry = (id: string): ActionTypeEntry => {
  const found = entries.find(item => item.definition.id === id);
  if (!found) throw new Error(`No action type ${id}`);
  return found;
};
const surveillance = sourceDocumentSchema.parse((documents as unknown[])[0]);
const KEY = "0b2f8a8e-6f1c-4d55-9d6e-0d2c6b7f1a11";
const QUOTE = "seen using +65 8777 8888";
const proof = (quote: string, changes: Partial<ProofState> = {}): ProofState =>
  ({open: true, document: surveillance, quote, missing: false, ...changes});
const base = {title: "Tan Wei Ming uses the Geylang phone", sourceDate: "2026-11-01", proof: EMPTY_PROOF, origin: null,
  expectedVersion: 7, idempotencyKey: KEY};

const pin: PinCandidate = {object_id: "p01", object_name: "Tan Wei Ming", object_version: 3, property: "nationality",
  property_label: "Nationality", assertion_id: "a-nat-3", text: "Malaysian", source: "CNB Surveillance",
  source_date: "2022-01-01", evidence_id: "JD-TEXT-t1"};

describe("the proposal payload", () => {
  it("builds a create_link payload with source_date and never a proposer_team_id", () => {
    // Given a Create link proposal with a padded title and an empty optional value.
    const payload = proposalPayload({...base, title: "  Tan Wei Ming uses the Geylang phone ", entry: entry("create_link"),
      parameters: {link_type: "uses", source: "p01", target: "ph1", note: ""}});
    // Then the payload carries the trimmed title, the set parameters and the source date, in the server's key order.
    expect(payload).toStrictEqual({title: "Tan Wei Ming uses the Geylang phone", action: "create_link", action_version: null,
      parameters: {link_type: "uses", source: "p01", target: "ph1"}, evidence_ids: [], source_date: "2026-11-01",
      expected_version: 7, idempotency_key: KEY});
    expect(Object.keys(payload)).toEqual(["title", "action", "action_version", "parameters", "evidence_ids", "source_date",
      "expected_version", "idempotency_key"]);
    // And no Team is ever named by the client.
    expect(payload).not.toHaveProperty("proposer_team_id");
    // And a custom type sends its active version.
    const custom = proposalPayload({...base, entry: entry("record_employment"), parameters: {person: "p01", employer: "o1"}});
    expect(custom).toMatchObject({action: "record_employment", action_version: 2, source_date: "2026-11-01"});
    expect(custom).not.toHaveProperty("proposer_team_id");
  });

  it("leaves the source date out of types that do not change the graph", () => {
    // Given a merge and a task proposal.
    const merge = proposalPayload({...base, title: "Merge the Tan records", entry: entry("merge_entities"),
      parameters: {target: "p01", other: "p02"}});
    const task = proposalPayload({...base, title: "Check the lease", entry: entry("create_task"), parameters: {}});
    // Then neither carries a source date.
    expect(merge).toStrictEqual({title: "Merge the Tan records", action: "merge_entities", action_version: null,
      parameters: {target: "p01", other: "p02"}, evidence_ids: [], expected_version: 7, idempotency_key: KEY});
    expect(task).not.toHaveProperty("source_date");
  });

  it("sends one proof document and its quote only when the quote is in it", () => {
    // Given a Create link proposal.
    const build = (state: ProofState) => proposalPayload({...base, entry: entry("create_link"), proof: state,
      parameters: {link_type: "uses", source: "p01", target: "ph1"}});
    // When the quote is in the document.
    const cited = build(proof(QUOTE));
    // Then the document and the quote are sent, before the source date.
    expect(cited).toMatchObject({evidence_ids: ["JD-TEXT-t1"], quote: QUOTE});
    expect(Object.keys(cited)).toEqual(["title", "action", "action_version", "parameters", "evidence_ids", "quote",
      "source_date", "expected_version", "idempotency_key"]);
    // When the quote is not in the document, or there is no proof.
    for (const state of [proof("this sentence is not there"), proof(""), EMPTY_PROOF]) {
      const payload = build(state);
      // Then no document and no quote key are sent.
      expect(payload.evidence_ids).toEqual([]);
      expect(payload).not.toHaveProperty("quote");
    }
  });

  it("builds the pin payload with the candidate's own evidence and no source date", () => {
    // Given the Malaysian nationality candidate, cited by JD-TEXT-t1.
    const payload = pinPayload(pin, "Use “Malaysian” for Nationality", "CNB record is newer", 7, KEY);
    // Then the pin names the candidate and the object version, cites the candidate's own proof and has no source date.
    expect(payload).toStrictEqual({title: "Use “Malaysian” for Nationality", action: "select_property_value",
      action_version: null, target_id: "p01", parameters: {}, evidence_ids: ["JD-TEXT-t1"],
      property_selection: {assertion_id: "a-nat-3", expected_object_version: 3, reason: "CNB record is newer"},
      expected_version: 7, idempotency_key: KEY});
    expect(Object.keys(payload)).toEqual(["title", "action", "action_version", "target_id", "parameters", "evidence_ids",
      "property_selection", "expected_version", "idempotency_key"]);
    // When the candidate has no proof.
    const bare = pinPayload({...pin, assertion_id: "a-nat-2", text: "Singaporean", evidence_id: null},
      "Use “Singaporean” for Nationality", "SPF confirmed it", 7, KEY);
    // Then it cites nothing.
    expect(bare.evidence_ids).toEqual([]);
    expect(bare).not.toHaveProperty("source_date");
    expect(bare).not.toHaveProperty("proposer_team_id");
  });

  it("refuses a source date after today with the server's sentence", () => {
    // Given late evening on 24 November 2026, local time.
    // Then today is that local date.
    expect(localToday(new Date(2026, 10, 24, 23, 30))).toBe("2026-11-24");
    expect(localToday(new Date(2026, 0, 5, 0, 5))).toBe("2026-01-05");
    // And a later date gets the server's own sentence, while today and earlier dates pass.
    expect(SOURCE_DATE_FUTURE).toBe("The source date can't be in the future");
    expect(sourceDateError("2026-11-25", "2026-11-24")).toBe(SOURCE_DATE_FUTURE);
    expect(sourceDateError("2027-01-01", "2026-11-24")).toBe(SOURCE_DATE_FUTURE);
    expect(sourceDateError("2026-11-24", "2026-11-24")).toBe("");
    expect(sourceDateError("2024-02-29", "2026-11-24")).toBe("");
    // And an empty or malformed date asks for one.
    expect(SOURCE_DATE_EMPTY).toBe("Enter the source date.");
    expect(sourceDateError("", "2026-11-24")).toBe(SOURCE_DATE_EMPTY);
    expect(sourceDateError("2026-1-5", "2026-11-24")).toBe(SOURCE_DATE_EMPTY);
    // And a well-shaped date that no calendar has asks for one too.
    expect(sourceDateError("2025-13-45", "2026-11-24")).toBe(SOURCE_DATE_EMPTY);
    expect(sourceDateError("2025-02-30", "2026-11-24")).toBe(SOURCE_DATE_EMPTY);
    expect(sourceDateError("2025-02-29", "2026-11-24")).toBe(SOURCE_DATE_EMPTY);
    // And a real date in the years 1 to 99, which the server accepts, passes as itself.
    expect(sourceDateError("0050-06-15", "2026-11-24")).toBe("");
    expect(sourceDateError("0001-01-01", "2026-11-24")).toBe("");
    expect(sourceDateError("0099-02-29", "2026-11-24")).toBe(SOURCE_DATE_EMPTY);
  });

  it("checks a quote against the exact document text", () => {
    // Given the surveillance log, whose text includes "seen using +65 8777 8888".
    // Then no proof at all, or an opened section with nothing chosen, is no proof.
    expect(proofStatus(EMPTY_PROOF)).toBe("none");
    expect(proofStatus({open: true, document: null, quote: "", missing: false})).toBe("none");
    // And a quote without a document, a document without a quote, or a missing document is incomplete.
    expect(proofStatus({open: true, document: null, quote: QUOTE, missing: false})).toBe("incomplete");
    expect(proofStatus(proof(""))).toBe("incomplete");
    expect(proofStatus(proof("   "))).toBe("incomplete");
    expect(proofStatus({open: true, document: null, quote: QUOTE, missing: true})).toBe("incomplete");
    // And words that are not in the text, or are in it with other capitals or spacing, are a bad quote.
    expect(proofStatus(proof("this sentence is not there"))).toBe("bad-quote");
    expect(proofStatus(proof("SEEN USING +65 8777 8888"))).toBe("bad-quote");
    expect(proofStatus(proof("seen  using"))).toBe("bad-quote");
    // And an exact passage, spaces included, is good.
    expect(proofStatus(proof(QUOTE))).toBe("ok");
    expect(proofStatus(proof(" seen using"))).toBe("ok");
    // And only good proof, or no proof where none is required, is ready.
    expect(proofReady("ok", true)).toBe(true);
    expect(proofReady("none", false)).toBe(true);
    expect(proofReady("none", true)).toBe(false);
    expect(proofReady("incomplete", false)).toBe(false);
    expect(proofReady("bad-quote", false)).toBe(false);
    expect(QUOTE_NOT_FOUND).toBe("That passage isn't in the document.");
    expect(QUOTE_EMPTY).toBe("Copy the exact words from the document.");
  });

  it("carries an assistant answer's origin without its sequence", () => {
    // Given a task drafted from an assistant answer.
    const payload = proposalPayload({...base, title: "Follow up the stash house", entry: entry("create_task"),
      parameters: {}, proof: proof("at the Geylang stash house"),
      origin: {kind: "assistant", conversation_id: "conversation-7", turn_id: "turn-9", sequence: 2}});
    // Then the origin names the conversation and the turn but not the sequence.
    expect(payload).toStrictEqual({title: "Follow up the stash house", action: "create_task", action_version: null,
      parameters: {}, evidence_ids: ["JD-TEXT-t1"], quote: "at the Geylang stash house",
      origin: {kind: "assistant", conversation_id: "conversation-7", turn_id: "turn-9"}, expected_version: 7,
      idempotency_key: KEY});
  });
});
