import {describe, expect, it} from "vitest";
import {orgChartSchema} from "./adminContracts";
import type {TeamView} from "./adminContracts";
import {d16Chart, extendedChart} from "./adminFixtures";
import {
  compareTeams, descendantIds, flattenTree, hasActiveDescendants, joinableTeams, moveTargets, sortedTeams, visibleRows,
} from "./orgTree";

const d16 = () => orgChartSchema.parse(d16Chart).root;
const extended = () => orgChartSchema.parse(extendedChart).root;
const ids = (teams: readonly {readonly id: string}[]) => teams.map(team => team.id);

function team(id: string, region: string, market: string, department: string): TeamView {
  return {id, parent_id: "T0001", label: `${department} ${market} ${region} (${id})`, department, market, region,
    function: "read", active_members: 0, version: 1, removed: false, remove_refusal: null};
}

describe("the org tree", () => {
  it("flattens the tree in the server's order with each Team's level", () => {
    // Given the D16 chart.
    const rows = flattenTree(d16());
    // Then the rows follow the server's preorder with the root at level 1.
    expect(rows.map(row => `${row.team.id}:${row.level}`))
      .toEqual(["T0001:1", "T0004:2", "T0002:2", "T0003:3", "T0005:2", "T0006:3"]);
    expect(rows.find(row => row.team.id === "T0003")?.ancestors).toEqual(["T0001", "T0002"]);
  });

  it("sorts Teams by region, market, department and id number, ignoring capitals", () => {
    // Given Teams that differ only in capitals, and ids of different lengths.
    // Then capitals do not count and a shorter id comes first.
    expect(compareTeams(team("T0010", "apac", "Singapore", "Cyber"), team("T0010", "APAC", "singapore", "CYBER"))).toBe(0);
    expect(compareTeams(team("T9999", "APAC", "Singapore", "Cyber"), team("T10000", "APAC", "Singapore", "Cyber")))
      .toBeLessThan(0);
    expect(compareTeams(team("T0002", "APAC", "Singapore", "Cyber"), team("T0001", "Global", "Global", "Cyber")))
      .toBeLessThan(0);
    expect(compareTeams(team("T0002", "APAC", "Singapore", "Narcotics"), team("T0003", "APAC", "Singapore", "Intel")))
      .toBeGreaterThan(0);
    // And the D16 Teams sort in D6 order.
    expect(ids(sortedTeams(d16()))).toEqual(["T0006", "T0004", "T0003", "T0002", "T0005", "T0001"]);
  });

  it("offers as Move targets every active Team except the Team and its descendants, in D6 order", () => {
    // Given the extended chart, where T0002 has T0007 and T0003 below it.
    // Then T0002 can move under every other active Team.
    expect(ids(moveTargets(extended(), "T0002"))).toEqual(["T0006", "T0004", "T0005", "T0001"]);
    expect([...descendantIds(extended(), "T0002")].sort()).toEqual(["T0003", "T0007"]);
    expect([...descendantIds(extended(), "T0004")]).toEqual(["T0008"]);
  });

  it("never offers a removed Team", () => {
    // Given the extended chart with the removed T0008.
    // Then T0003's targets leave it out.
    expect(ids(moveTargets(extended(), "T0003"))).toEqual(["T0006", "T0007", "T0004", "T0002", "T0005", "T0001"]);
  });

  it("knows whether a Team has active Teams below it", () => {
    // Given the extended chart.
    // Then only active descendants count.
    expect(hasActiveDescendants(extended(), "T0002")).toBe(true);
    expect(hasActiveDescendants(extended(), "T0003")).toBe(false);
    expect(hasActiveDescendants(extended(), "T0004")).toBe(false);
  });

  it("filters by label and keeps each match's ancestors", () => {
    // Given the D16 rows.
    const rows = flattenTree(d16());
    // Then a filter keeps each match with its ancestors, whatever is collapsed.
    expect(ids(visibleRows(rows, new Set(["T0002"]), "  INTEL ").map(row => row.team))).toEqual(["T0001", "T0002", "T0003"]);
    // And without a filter a collapsed Team hides its descendants.
    expect(ids(visibleRows(rows, new Set(["T0002"]), "").map(row => row.team)))
      .toEqual(["T0001", "T0004", "T0002", "T0005", "T0006"]);
    expect(ids(visibleRows(rows, new Set(), "").map(row => row.team)))
      .toEqual(["T0001", "T0004", "T0002", "T0003", "T0005", "T0006"]);
    // And a filter that matches nothing leaves no row.
    expect(visibleRows(rows, new Set(), "zzz")).toEqual([]);
  });

  it("lists joinable Teams: active Teams in D6 order", () => {
    // Given the extended chart.
    // Then every active Team is listed in D6 order, without the removed T0008.
    expect(ids(joinableTeams(extended()))).toEqual(["T0006", "T0007", "T0004", "T0003", "T0002", "T0005", "T0001"]);
  });
});
