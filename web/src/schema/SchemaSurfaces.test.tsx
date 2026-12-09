import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import {beforeEach, describe, expect, it, vi} from "vitest";
import type {Eligibility} from "../data/useApproval";
import {ActionTypeRow} from "./ActionTypesTab";
import {DefinitionView} from "./DefinitionView";
import {
  actionEntry, buttonsNamed, preview, shipment, shipmentChange, statusChange, typeEntry, textOf, typeRegistry,
  withSession,
} from "./schemaFixtures";
import {TypeChangeDiff} from "./TypeChangeDiff";
import {TypeEditor} from "./TypeEditor";
import {ImpactSummary} from "./TypeImpact";
import {valueTypeOptions} from "./typeDraft";

const SELF = "You proposed this change";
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
const actionPath = (version: number) => `action-types/record_employment/versions/${version}/approval`;
const actionRow = (id: string) => renderToStaticMarkup(withSession(<ActionTypeRow entry={actionEntry(id)}
  onLog={() => {}} onEdit={() => {}} onChanged={() => {}} />));
const definition = (kind: "object" | "link" | "value" | "interface", id: string) => {
  const entry = typeEntry(kind, id);
  return textOf(renderToStaticMarkup(withSession(<DefinitionView kind={entry.kind} definition={entry.definition}
    registry={typeRegistry} />)));
};

const editor = (entry = shipment) => renderToStaticMarkup(withSession(<TypeEditor registry={typeRegistry} kind="object"
  entry={entry} onCancel={vi.fn()} onSent={vi.fn()} />));
const control = (html: string, id: string) => html.match(new RegExp(`<(input|select|textarea)[^>]*id="${id}"[^>]*>`))?.[0] ?? "";

beforeEach(() => {
  approvals.byPath.clear();
  approvals.asked.length = 0;
});

describe("the schema surfaces", () => {
  it("describes object, link, value and interface definitions", () => {
    // Given one saved type of each kind.
    const object = definition("object", "shipment");
    const link = definition("link", "ships");
    const crate = definition("value", "crate_count");
    const named = definition("interface", "named");
    // Then each reads its properties, pairs or limits in words, with its JSON one click away.
    expect(object).toContain("Declared crates declared_crates · integer · required");
    expect(object).toContain("View JSON");
    expect(link).toContain("Directed · Many to many: any number on each side");
    expect(link).toContain("Source reads “ships” · target reads “shipped by”");
    expect(link).toContain("party → shipment");
    expect(crate).toContain("Holds integer values: 0–100 · unit crates");
    expect(definition("value", "incoterm")).toContain("Holds text values: one of FOB, CIF");
    expect(named).toContain("Name name · text · required");
  });

  it("shows each action type's review and no proposer roles", () => {
    // Given a custom type with a saved draft and a built-in type.
    const custom = actionRow("record_employment");
    const builtin = actionRow("create_task");
    // Then each row names its id, versions and review, and the draft note.
    expect(custom).toContain('aria-label="Action type Record employment"');
    expect(custom).toContain('role="group"');
    expect(textOf(custom)).toContain("record_employment · latest v2 · active v1 · review: approver");
    expect(textOf(custom)).toContain("Draft v2 is saved; proposals use v1 until it is activated.");
    expect(custom).toContain('aria-label="Log for Record employment"');
    expect(custom).toContain('aria-label="New version of Record employment"');
    expect(textOf(builtin)).toContain("create_task · review: automatic");
    expect(builtin).toContain('aria-label="Log for Create task"');
    // And no row speaks of proposer roles, and a built-in has no version or activation control.
    for (const html of [custom, builtin]) expect(textOf(html)).not.toMatch(/proposer|investigator|reviewer/i);
    expect(textOf(builtin)).not.toMatch(/New version|Activate|Deactivate/);
    expect(approvals.asked.filter(item => item !== null && item.includes("create_task"))).toEqual([]);
  });

  it("gates Activate with the server's reason", () => {
    // Given ana, who saved draft v2, and whose Team can't approve v1.
    approvals.byPath.set(actionPath(2), ready(false, SELF));
    approvals.byPath.set(actionPath(1), ready(false, HIGHER));
    const gated = actionRow("record_employment");
    // Then Activate v2 and Deactivate are inert, each with the server's reason for its version.
    expect(buttonsNamed(gated, "Activate v2")[0]?.attrs).toContain(`data-reason="${SELF}"`);
    expect(buttonsNamed(gated, "Deactivate")[0]?.attrs).toContain(`data-reason="${HIGHER}"`);
    expect(new Set(approvals.asked.filter(item => item !== null))).toEqual(new Set([actionPath(2), actionPath(1)]));
    // When ben, who may approve both, sees the same row.
    approvals.byPath.set(actionPath(2), ready(true, null));
    approvals.byPath.set(actionPath(1), ready(true, null));
    const open = actionRow("record_employment");
    // Then both controls are live and named after the type.
    expect(open).toContain('aria-label="Activate v2 of Record employment"');
    expect(open).toContain('aria-label="Deactivate Record employment"');
    expect(open).not.toContain("data-reason");
  });

  it("summarises the impact of a type change", () => {
    // Given a constraining preview that flags two records and a pending shipment change and status change.
    const impact = renderToStaticMarkup(withSession(<ImpactSummary preview={preview}
      subject={{kind: "object", label: "Shipment", version: 2, isNew: false}} />));
    const diff = renderToStaticMarkup(withSession(<TypeChangeDiff change={shipmentChange} registry={typeRegistry}
      proposedBy="ana" pending={false} />));
    const status = textOf(renderToStaticMarkup(withSession(<TypeChangeDiff change={statusChange}
      registry={typeRegistry} proposedBy="ana" pending={false} />)));
    // Then the impact counts, flagged records, stale proposals and references read in words.
    const text = textOf(impact);
    expect(text).toContain("Constraining: 2 visible records will be flagged");
    expect(text).toMatch(/Records moving to the new version\s*3/);
    expect(text).toMatch(/Records to be flagged\s*2/);
    expect(text).toContain("Out of range · 2 records");
    expect(text).toContain("Pending proposals that will go stale: p4");
    expect(text).toContain("Referenced by datasets manifests");
    // And a flagged record opens on the graph.
    expect(impact).toContain('href="/graph?seed=S2"');
    expect(text).toContain("HL-2");
    // And the diff heads the change, classifies it, strikes the retired property and gives the why without raw JSON.
    const plain = textOf(diff);
    expect(plain).toContain("Object type shipment: v1 → v2");
    expect(plain).toContain("Constraining");
    expect(diff).toMatch(/<s>Retired description<\/s>/);
    expect(plain).toContain("Why: Track incoterms");
    expect(diff).not.toContain("&quot;properties&quot;");
    expect(status).toContain("Status of shipment: Active → Deprecated");
    expect(status).toContain("Why: Replaced by consignment");
  });
});

describe("type editor form", () => {
  it("keeps existing property names and kinds read-only and offers no delete control", () => {
    const html = editor();
    for (const index of [0, 1, 2, 3]) {
      expect(control(html, `type-properties-${index}-name`)).toContain('readOnly=""');
      expect(control(html, `type-properties-${index}-kind`)).toMatch(/^<input[^>]*readOnly=""/);
    }
    expect(control(html, "type-properties-2-kind")).toContain('value="integer"');
    expect(html).not.toMatch(/Remove (name|description|declared_crates|received_crates)/);
    expect(html).toContain("Add property");
  });

  it("offers only value types whose base matches the kind", () => {
    expect(valueTypeOptions(typeRegistry, "integer", null).map(option => option.label)).toEqual(["Crate count · v1"]);
    expect(valueTypeOptions(typeRegistry, "text", null).map(option => option.label)).toEqual(["Incoterm · v1"]);
    expect(valueTypeOptions(typeRegistry, "boolean", null)).toEqual([]);
    const row = control(editor(), "type-properties-3-value_type");
    expect(row).toMatch(/^<select/);
    const html = editor();
    const select = html.slice(html.indexOf('id="type-properties-3-value_type"'), html.indexOf("</select>", html.indexOf('id="type-properties-3-value_type"')));
    expect(select).toContain("Crate count · v1");
    expect(select).not.toContain("Incoterm");
  });
});
