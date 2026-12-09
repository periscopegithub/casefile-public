import {describe, expect, it} from "vitest";
import {
  FUNCTIONS, FUNCTION_LABELS, displayNameProblem, orgChartSchema, replicatePreviewSchema, staffIdProblem,
  teamAccessViewSchema, teamFieldProblem, userListSchema,
} from "./adminContracts";
import {
  accessT0001, accessT0002, accessT0003, accessT0003Removed, accessT0007, childrenPreviewT0002, d16Chart, d16Users,
  extendedChart, mixedPreview, noChangePreview, parentPreviewT0003,
} from "./adminFixtures";

const STAFF_ID_FORMAT = "Staff ids use letters, digits, dot, underscore or hyphen (up to 40).";
const DISPLAY_NAME_LENGTH = "Display names must be 1 to 120 characters.";

describe("admin contracts", () => {
  it("parses the org chart as GET /api/admin/org sends it", () => {
    // Given the D16 chart as the server sends it.
    const chart = orgChartSchema.parse(d16Chart);
    // Then the nested children keep their order.
    expect(chart.root.id).toBe("T0001");
    expect(chart.root.children.map(team => team.id)).toEqual(["T0004", "T0002", "T0005"]);
    expect(chart.root.children[1]?.children.map(team => team.id)).toEqual(["T0003"]);
    expect(chart.root.children[2]?.children.map(team => team.id)).toEqual(["T0006"]);
    expect(chart.root.remove_refusal).toBe("The root Team can't be removed.");
    expect(chart.root.children[1]?.function).toBe("read_approve");
    expect(chart.root.active_members).toBe(2);
  });

  it("labels the three functions as D6 does", () => {
    // Then the select order and the labels are exact.
    expect(FUNCTIONS).toEqual(["read", "read_approve", "global_approver"]);
    expect(FUNCTION_LABELS).toEqual({read: "Read only", read_approve: "Read and approve",
      global_approver: "Global approver"});
  });

  it("accepts staff ids that match the D6 pattern", () => {
    // Given staff ids inside the D6 pattern, up to 40 characters.
    // Then none is refused.
    for (const value of ["kim", "a", "A.b_c-9", "k".repeat(40)]) expect(staffIdProblem(value)).toBeNull();
  });

  it("refuses every other staff id with D6's sentence", () => {
    // Given staff ids outside the pattern: empty, a leading dot or hyphen, a space, a newline, a slash, an accent, 41 long.
    // Then each is refused with the D6 sentence.
    for (const value of ["", ".kim", "-kim", "kim lee", "kim\n", "ki/m", "kím", "k".repeat(41)]) {
      expect(staffIdProblem(value)).toBe(STAFF_ID_FORMAT);
    }
  });

  it("checks Team fields with the org_rules sentences", () => {
    // Given a valid set of fields.
    const valid = {department: "Cyber", market: "Hong Kong", region: "APAC"};
    // Then a blank department wins over a long market, which wins over a blank region.
    expect(teamFieldProblem({department: "  ", market: "m".repeat(81), region: ""}))
      .toBe("Department must be 1 to 80 characters.");
    expect(teamFieldProblem({...valid, market: "m".repeat(81), region: ""})).toBe("Market must be 1 to 80 characters.");
    expect(teamFieldProblem({...valid, region: " "})).toBe("Region must be 1 to 80 characters.");
    // And trimmed fields of 1 to 80 characters pass.
    expect(teamFieldProblem({...valid, department: "  Cyber  "})).toBeNull();
    expect(teamFieldProblem({...valid, market: "m".repeat(80)})).toBeNull();
  });

  it("checks display names as trimmed 1 to 120 characters", () => {
    // Given names around the limits.
    // Then blank and over-long names are refused and trimmed names inside the limits pass.
    expect(displayNameProblem("")).toBe(DISPLAY_NAME_LENGTH);
    expect(displayNameProblem("   ")).toBe(DISPLAY_NAME_LENGTH);
    expect(displayNameProblem("n".repeat(121))).toBe(DISPLAY_NAME_LENGTH);
    expect(displayNameProblem(`  ${"n".repeat(120)}  `)).toBeNull();
    expect(displayNameProblem("Kim Lee")).toBeNull();
  });

  it("parses access views, replicate previews and user lists", () => {
    // Given every access view, preview and user fixture.
    // Then they parse.
    for (const view of [accessT0001, accessT0002, accessT0003, accessT0003Removed, accessT0007]) {
      expect(teamAccessViewSchema.parse(view).sections.map(section => section.title)).toEqual(["External sources", "Teams"]);
    }
    for (const preview of [parentPreviewT0003, mixedPreview, noChangePreview, childrenPreviewT0002]) {
      expect(replicatePreviewSchema.safeParse(preview).success).toBe(true);
    }
    expect(userListSchema.parse(d16Users).map(user => user.staff_id)).toEqual(
      ["ana", "ben", "cara", "gil", "hal", "ida", "local-developer", "vic", "zoe"]);
    expect(orgChartSchema.safeParse(extendedChart).success).toBe(true);
    // And an unknown function is refused.
    const root = (d16Chart as {readonly root: Record<string, unknown>}).root;
    expect(orgChartSchema.safeParse({root: {...root, function: "approve_all"}}).success).toBe(false);
  });
});
