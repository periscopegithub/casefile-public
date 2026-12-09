import {describe, expect, it} from "vitest";
import {presentationSchema} from "../api/contracts";
import {presentation} from "../entities/entitiesTestSupport";
import {sourceDocumentSchema, typeRegistrySchema} from "./proposalContracts";
import {EMPTY_PROOF} from "./proposalPayload";
import type {ProofState} from "./proposalPayload";
import {
  canAdvance, confirmLine, endpoints, initialWizard, linkOptions, queryBody, selectTarget, wizardPayload,
} from "./wizardState";
import type {LinkOption, WizardState} from "./wizardState";
import {documents, registry} from "./proposalsTestSupport";

const types = typeRegistrySchema.parse(registry);
const shown = presentationSchema.parse(presentation);
const surveillance = sourceDocumentSchema.parse((documents as unknown[])[0]);
const TODAY = "2026-11-24";
const KEY = "4f9c2d1e-8b7a-4c3d-9e2f-1a0b9c8d7e6f";
const tan = {id: "p01", name: "Tan Wei Ming", type_id: "person"};
const phone = {id: "ph1", name: "+65 8777 8888", type_id: "phone"};
const uses = (direction: "forward" | "reverse"): LinkOption => ({id: "uses", label: "USES", direction, directional: false});
const proof = (quote: string): ProofState => ({open: true, document: surveillance, quote, missing: false});

function at(step: WizardState["step"], changes: Partial<WizardState> = {}): WizardState {
  return {...initialWizard(TODAY), step, targetType: "phone", target: phone, option: uses("forward"), ...changes};
}

describe("the add relationship wizard state", () => {
  it("offers forward and reverse relationship types once each, active ones only", () => {
    // Given the type registry, where USES allows person to phone and OWNS allows both ways between person and organization.
    // Then a person to a phone offers USES forward, and a phone to a person offers it in reverse.
    expect(linkOptions(types, shown, "person", "phone")).toEqual([uses("forward")]);
    expect(linkOptions(types, shown, "phone", "person")).toEqual([uses("reverse")]);
    // And a person to an organization offers OWNS and Employed forward, never the deprecated Contracted.
    expect(linkOptions(types, shown, "person", "organization")).toEqual([
      {id: "owns", label: "OWNS", direction: "forward", directional: true},
      {id: "employed", label: "Employed", direction: "forward", directional: true}]);
    // And an organization to a person offers OWNS forward once, and Employed only in reverse.
    expect(linkOptions(types, shown, "organization", "person")).toEqual([
      {id: "owns", label: "OWNS", direction: "forward", directional: true},
      {id: "employed", label: "Employed", direction: "reverse", directional: true}]);
    // And no type links a person and a text, and nothing is offered without a registry.
    expect(linkOptions(types, shown, "person", "text")).toEqual([]);
    expect(linkOptions(null, shown, "person", "phone")).toEqual([]);
    // And the registry label stands in when the presentation has none.
    expect(linkOptions(types, null, "person", "phone")).toEqual([{...uses("forward"), label: "Uses"}]);
  });

  it("allows each step forward only when it is complete", () => {
    // Given a fresh wizard.
    const fresh = initialWizard(TODAY);
    expect(fresh).toEqual({step: 1, targetType: null, target: null, option: null, sourceDate: TODAY, proof: EMPTY_PROOF});
    // Then each step needs its own choice.
    expect(canAdvance(fresh, TODAY)).toBe(false);
    expect(canAdvance({...fresh, targetType: "phone"}, TODAY)).toBe(true);
    expect(canAdvance(at(2, {target: null}), TODAY)).toBe(false);
    expect(canAdvance(at(2), TODAY)).toBe(true);
    expect(canAdvance(at(3, {option: null}), TODAY)).toBe(false);
    expect(canAdvance(at(3), TODAY)).toBe(true);
    // And the relationship step needs a source date no later than today.
    expect(canAdvance(at(3, {sourceDate: "2026-11-25"}), TODAY)).toBe(false);
    expect(canAdvance(at(3, {sourceDate: ""}), TODAY)).toBe(false);
    expect(canAdvance(at(3, {sourceDate: "2026-11-01"}), TODAY)).toBe(true);
    // And proof that is either absent or complete with a quote found in the document.
    expect(canAdvance(at(3, {proof: proof("this sentence is not there")}), TODAY)).toBe(false);
    expect(canAdvance(at(3, {proof: proof("")}), TODAY)).toBe(false);
    expect(canAdvance(at(3, {proof: proof("seen using +65 8777 8888")}), TODAY)).toBe(true);
    // And the confirm step has no next step.
    expect(canAdvance(at(4), TODAY)).toBe(false);
  });

  it("writes the confirm line from source to target", () => {
    // Given Tan Wei Ming and his phone.
    // Then a forward option reads from Tan Wei Ming to the phone.
    expect(confirmLine(tan, at(4))).toBe("Tan Wei Ming —[USES]→ +65 8777 8888");
    expect(endpoints(tan, at(4))).toEqual([tan, phone]);
    // And from the phone, a reverse option still reads from Tan Wei Ming to the phone.
    const reverse = at(4, {targetType: "person", target: tan, option: uses("reverse")});
    expect(confirmLine(phone, reverse)).toBe("Tan Wei Ming —[USES]→ +65 8777 8888");
    expect(endpoints(phone, reverse)).toEqual([tan, phone]);
  });

  it("builds the create_link payload with the source date and the proof", () => {
    // Given a completed wizard with a good quote.
    const state = at(4, {sourceDate: "2026-11-01", proof: proof("seen using +65 8777 8888")});
    // Then the payload links the source to the target, with the source date and the proof, and names no Team.
    const payload = wizardPayload(tan, state, 7, KEY);
    expect(payload).toStrictEqual({title: "Tan Wei Ming USES +65 8777 8888", action: "create_link", action_version: null,
      parameters: {link_type: "uses", source: "p01", target: "ph1"}, evidence_ids: ["JD-TEXT-t1"],
      quote: "seen using +65 8777 8888", source_date: "2026-11-01", expected_version: 7, idempotency_key: KEY});
    expect(payload).not.toHaveProperty("proposer_team_id");
    // And without proof it cites nothing, and a reverse option swaps the endpoints.
    const reverse = wizardPayload(phone, at(4, {targetType: "person", target: tan, option: uses("reverse")}), 7, KEY);
    expect(reverse).toStrictEqual({title: "Tan Wei Ming USES +65 8777 8888", action: "create_link", action_version: null,
      parameters: {link_type: "uses", source: "p01", target: "ph1"}, evidence_ids: [], source_date: TODAY,
      expected_version: 7, idempotency_key: KEY});
    // And the step 2 query asks for ten entities of the target type, unsorted, with a trimmed search.
    expect(queryBody("phone", "  8777 ")).toEqual({type_id: "phone", q: "8777", sort: null, order: "asc", page: 1,
      per_page: 10});
  });

  it("keeps the chosen relationship when the same entity is chosen again", () => {
    // Given a wizard back on step 2 with a phone and USES already chosen.
    const state = at(2);
    // When the same phone is chosen again.
    // Then the relationship stays chosen.
    expect(selectTarget(state, {...phone})).toStrictEqual({...state, target: phone});
    // And choosing another phone clears the relationship.
    const other = {id: "ph2", name: "+65 9111 2222", type_id: "phone"};
    expect(selectTarget(state, other)).toStrictEqual({...state, target: other, option: null});
  });
});
