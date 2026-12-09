import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import {beforeEach, describe, expect, it, vi} from "vitest";
import type {Eligibility} from "../data/useApproval";
import {buttonsNamed, editorActions, editorEntry, editorRegistry, firings, textOf, withSession} from "./automationFixtures";
import {triggerEntrySchema} from "./triggerContracts";
import type {TriggerEntry} from "./triggerContracts";
import {TriggerEditor} from "./TriggerEditor";
import {FiringsTable} from "./TriggerFirings";
import {TriggerRow} from "./TriggerRow";

const HIGHER = "Only a higher Team or a global approver can approve this change";

// Contract D-6: eligibility comes from useApproval(path); a static render answers it per path from this table.
const approvals = vi.hoisted(() => ({byPath: new Map<string, Eligibility>(), asked: [] as (string | null)[]}));

vi.mock("../data/useApproval", async importOriginal => {
  const actual = await importOriginal<typeof import("../data/useApproval")>();
  return {...actual, useApproval: (path: string | null): Eligibility => {
    approvals.asked.push(path);
    return (path === null ? undefined : approvals.byPath.get(path)) ?? actual.NO_ELIGIBILITY;
  }};
});

vi.mock("../data/GatedButton", () => ({
  GatedButton: ({label, reason}: {readonly label: string; readonly reason: string}) =>
    createElement("button", {type: "button", "aria-disabled": "true", "data-reason": reason}, label),
}));

const ready = (canApprove: boolean, reason: string | null): Eligibility =>
  ({status: "ready", can_approve: canApprove, reason, error: "", reload: () => {}});
const path = (version: number) => `triggers/flag_high_value/versions/${version}/approval`;

const trigger = (extra: object) => triggerEntrySchema.parse({definition: editorEntry().definition, revision: 2, ...extra});
const paused = trigger({active_version: 1, latest_version: 1, status: "paused", paused_reason: "flood", activated_by: "ben"});
const withDraft = trigger({active_version: 1, latest_version: 2, status: "active", activated_by: "ben",
  last_fired_at: "2026-11-21T10:00:00Z", draft: {...editorEntry().definition, version: 2}});
const inactive = trigger({active_version: null, latest_version: 1, status: "inactive"});

function row(value: TriggerEntry): string {
  return renderToStaticMarkup(withSession(<TriggerRow entry={value} focused={false} onEdit={() => {}}
    onChanged={() => {}} />));
}

const render = (value: TriggerEntry | null) => renderToStaticMarkup(withSession(<TriggerEditor entry={value}
  registry={editorRegistry} actionTypes={editorActions} onCancel={() => {}} onSaved={() => {}} />));
const entry = editorEntry;

beforeEach(() => {
  approvals.byPath.clear();
  approvals.asked.length = 0;
});

describe("the automation surfaces", () => {
  it("describes a paused, an active and an inactive trigger", () => {
    // Given a paused trigger, an active one with a newer saved version, and an inactive one, before eligibility is known.
    const pausedText = textOf(row(paused));
    const activeText = textOf(row(withDraft));
    const inactiveHtml = row(inactive);
    // Then each row names its status, who activated it and when it last fired.
    expect(pausedText).toContain("Flag high-value shipments");
    expect(pausedText).toContain("Paused: too many firings");
    expect(pausedText).toContain("Activated by ben · version 1");
    expect(activeText).toContain("Active");
    expect(activeText).toContain("Version 2 is saved but not active");
    expect(activeText).toContain("Last fired");
    expect(activeText).toContain("Large declared crate counts");
    expect(textOf(inactiveHtml)).toContain("Inactive");
    expect(textOf(inactiveHtml)).toContain("Not fired yet");
    expect(textOf(inactiveHtml)).not.toContain("Activated by");
    expect(inactiveHtml).toContain('aria-label="Trigger Flag high-value shipments"');
    expect(inactiveHtml).toContain('role="group"');
    // And each offers its firings and a new version, but no decision control while eligibility is unknown.
    expect(inactiveHtml).toContain('aria-label="Firings for Flag high-value shipments"');
    expect(inactiveHtml).toContain('aria-label="New version of Flag high-value shipments"');
    for (const html of [row(paused), row(withDraft), inactiveHtml]) {
      expect(textOf(html)).not.toMatch(/Activate version|Deactivate|Resume/);
    }
  });

  it("shows an ineligible approver inert Activate and Deactivate buttons with the reason", () => {
    // Given vic, whose Team can't approve either version.
    approvals.byPath.set(path(1), ready(false, HIGHER));
    approvals.byPath.set(path(2), ready(false, HIGHER));
    // When the active trigger with a newer saved version renders.
    const html = row(withDraft);
    // Then Activate version 2 and Deactivate are inert and carry the server's reason, with nothing else to press.
    for (const label of ["Activate version 2", "Deactivate"]) {
      const found = buttonsNamed(html, label);
      expect(found).toHaveLength(1);
      expect(found[0]?.attrs).toContain('aria-disabled="true"');
      expect(found[0]?.attrs).toContain(`data-reason="${HIGHER}"`);
    }
    expect(textOf(html)).not.toContain("Resume");
    // And eligibility was asked for the latest version and for the active version.
    expect(new Set(approvals.asked.filter(item => item !== null))).toEqual(new Set([path(2), path(1)]));
    // When the paused trigger renders.
    const pausedHtml = row(paused);
    // Then Resume and Deactivate are inert with the same reason, and no Activate is offered.
    for (const label of ["Resume", "Deactivate"]) {
      expect(buttonsNamed(pausedHtml, label)[0]?.attrs).toContain(`data-reason="${HIGHER}"`);
    }
    expect(textOf(pausedHtml)).not.toContain("Activate version");
  });

  it("offers Activate, Resume and Deactivate to an eligible approver", () => {
    // Given ben, who may approve every version.
    approvals.byPath.set(path(1), ready(true, null));
    approvals.byPath.set(path(2), ready(true, null));
    // When the three triggers render.
    const active = row(withDraft), stopped = row(paused), fresh = row(inactive);
    // Then the controls of each state are live, named after the trigger.
    const activate = buttonsNamed(active, "Activate version 2");
    expect(activate).toHaveLength(1);
    expect(activate[0]?.attrs).not.toContain("aria-disabled");
    expect(active).toContain('aria-label="Deactivate Flag high-value shipments"');
    expect(stopped).toContain('aria-label="Resume Flag high-value shipments"');
    expect(stopped).toContain('aria-label="Deactivate Flag high-value shipments"');
    expect(buttonsNamed(fresh, "Activate version 1")).toHaveLength(1);
    expect(fresh).not.toContain("Deactivate");
    expect(`${active}${stopped}${fresh}`).not.toContain("data-reason");
    // And no eligibility is asked for a control that is not offered.
    approvals.asked.length = 0;
    row(inactive);
    expect(approvals.asked.filter(item => item !== null)).toEqual([path(1)]);
  });

  it("labels firing outcomes and links records to the graph and proposals to the review", () => {
    // Given three firings: a proposal for S001, a skip for S002 and a refusal on link L9.
    const html = renderToStaticMarkup(withSession(<FiringsTable label="Flag high-value shipments" items={firings} />));
    const text = textOf(html);
    // Then the table names the trigger and each outcome and detail in words.
    expect(html).toContain('aria-label="Firings of Flag high-value shipments"');
    for (const word of ["Proposed", "Skipped", "Refused", "Proposal drafted for review", "Rate limit reached"]) {
      expect(text).toContain(word);
    }
    // And a record opens on the graph, a proposal in the review, and a link-only firing stays text.
    expect(html).toContain('href="/graph?seed=S001"');
    expect(html).toContain('href="/graph?seed=S002"');
    expect(text).toContain("Show on the graph");
    expect(html).toContain('href="/review?tab=all&amp;proposal=p1"');
    expect(text).toContain("Open proposal");
    expect(text).toContain("L9");
    expect(html).not.toContain("seed=L9");
  });
});

describe("trigger editor", () => {
  it("starts a new trigger with an editable id, current object types and the enters-set condition", () => {
    const html = render(null);
    expect(html).toContain("New trigger");
    expect(html).toMatch(/id="trigger-id"/);
    expect(html).toContain(">Shipment</option>");
    expect(html).toContain(">Party</option>");
    expect(html).not.toContain(">Vessel</option>");
    expect(html).toMatch(/<input[^>]*checked=""[^>]*value="enters_set"|<input[^>]*value="enters_set"[^>]*checked=""/);
    for (const text of ["Enters this set", "A watched property changes", "A new link of type", "At most", "per hour"])
      expect(html).toContain(text);
  });

  it("prefills a new version, fixes the id and offers only current properties to watch", () => {
    const html = render(entry());
    expect(html).toContain("New version 2 of Flag high-value shipments");
    expect(html).not.toMatch(/id="trigger-id"/);
    expect(html).toContain("flag_high_value");
    expect(html).toMatch(/value="declared_crates"[^>]*checked=""|checked=""[^>]*value="declared_crates"/);
    expect(html).toContain("Choose up to 5 properties");
  });

  it("offers link types that touch the watched type for link conditions", () => {
    const html = render(entry({condition: {kind: "link_created", link_type: "ships"}}));
    expect(html).toMatch(/id="trigger-condition-link_type"/);
    expect(html).toContain(">Ships</option>");
  });

  it("binds each parameter with the choices its kind allows and cites the source when the action needs evidence", () => {
    const html = render(entry());
    expect(html).toContain("Review shipment");
    // Contract D-36: the non-proposable built-in Change a type replaces the old excluded built-in.
    expect(html).not.toContain(">Change a type<");
    expect(html).not.toContain(">Unreleased<");
    expect(html).toMatch(/id="trigger-effect-parameters-shipment"/);
    expect(html).toContain(">The object</option>");
    expect(html).toContain('value="Check the manifest"');
    expect(html).toContain("Cite the change&#x27;s source");
    expect(html).toContain("Will cite the change&#x27;s source");
    expect(html).toContain("Route can be bound only by a link trigger");
  });

  it("hides the citation choice for actions that need no evidence", () => {
    const html = render(entry({effect: {action: "create_task", title: "Look again", parameters: {}}}));
    expect(html).not.toContain("Cite the change&#x27;s source");
    expect(html).not.toMatch(/trigger-effect-parameters-/);
  });
});
