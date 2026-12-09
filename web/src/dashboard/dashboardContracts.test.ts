import {describe, expect, it} from "vitest";
import {kpisSchema} from "./dashboardContracts";
import {kpis} from "./screensTestSupport";

describe("the dashboard contracts", () => {
  it("parses the KPIs with every type, zero counts included", () => {
    // Given the KPIs as the server sends them, a type with no records among them.
    const parsed = kpisSchema.parse(kpis);
    // Then every type is kept in the server's order, zero counts too.
    expect(parsed.types.map(type => type.type_id)).toEqual(["person", "organization", "meeting", "phone", "text",
      "vessel"]);
    expect(parsed.types[2]).toEqual({type_id: "meeting", label: "Meeting", count: 0});
    expect([parsed.links, parsed.awaiting_my_approval]).toEqual([42, 2]);
  });

  it("refuses a negative count or missing totals", () => {
    // Given KPIs with a negative count, or without one of the totals.
    const base = kpis as {types: object[]; links: number; awaiting_my_approval: number};
    const negative = {...base, types: [{type_id: "person", label: "Person", count: -1}]};
    const {links: _links, ...noLinks} = base;
    const {awaiting_my_approval: _awaiting, ...noAwaiting} = base;
    // Then each is refused.
    for (const raw of [negative, noLinks, noAwaiting]) expect(kpisSchema.safeParse(raw).success).toBe(false);
  });
});
