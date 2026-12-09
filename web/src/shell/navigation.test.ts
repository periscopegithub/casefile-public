import {afterEach, describe, expect, it, vi} from "vitest";
import {presentationSchema, sessionSchema} from "../api/contracts";
import type {Presentation, Session} from "../api/contracts";
import {adminItems, filterPages, groupTypes, isActive, mainItems, pageLinks} from "./navigation";
import {
  PANE_DEFAULT, PANE_MAX, PANE_MIN, PANE_OPEN_KEY, PANE_SIZE_KEY, SIDEBAR_PINNED_KEY, readPaneOpen, readPaneSize,
  readSidebarPinned, writePaneOpen, writePaneSize, writeSidebarPinned,
} from "./panePrefs";

const team = {id: "T0001", label: "Head office Global Global (T0001)", function: "global_approver"};
const session = (is_admin: boolean, ai_admin: boolean, withTeam = true): Session =>
  sessionSchema.parse({user: {staff_id: "s", display_name: "S", is_admin}, team: withTeam ? team : null, ai_admin});
const type = (plural: string, category?: string) => ({label: plural, plural, category: category ?? "object",
  color: "#6b7280", icon: "Circle", columns: [], search_fields: ["name"], display_field: "name"});
const teamPages = [["Dashboard", "/"], ["Entities", "/entities"], ["Graph", "/graph"], ["Review", "/review"],
  ["Sources", "/sources"], ["Data", "/data"], ["Summaries & dashboards", "/insights"], ["Hypotheses", "/hypotheses"],
  ["Automation", "/automation"], ["Schema", "/schema"]];
const adminPages = [["Org chart", "/admin/org"], ["Users", "/admin/users"]];
const aiPage = [["Organisation AI", "/settings/ai"]];
const pairs = (links: readonly {readonly label: string; readonly href: string}[]) => links.map(link => [link.label, link.href]);

function memoryStorage(initial: Record<string, string> = {}) {
  const values = new Map(Object.entries(initial));
  return {values, storage: {getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, String(value)); },
    removeItem: (key: string) => { values.delete(key); }}};
}

afterEach(() => { vi.unstubAllGlobals(); });

describe("the shell's navigation", () => {
  it("orders the main items as D4", () => {
    // Given the main sidebar items.
    // Then they follow D4 and D-35, with Entities as its own group.
    expect(mainItems.map(item => [item.label, item.href, item.name])).toEqual([
      ["Dashboard", "/", "dashboard"], ["Graph", "/graph", "graph"], ["Review", "/review", "review"],
      ["Sources", "/sources", "sources"], ["Data", "/data", "data"], ["Summaries & dashboards", "/insights", "insights"],
      ["Hypotheses", "/hypotheses", "hypotheses"], ["Automation", "/automation", "automation"],
      ["Schema", "/schema", "schema"]]);
    expect(mainItems.every(item => item.icon !== undefined)).toBe(true);
  });

  it("adds Org chart and Users for system admins and Organisation AI for AI admins", () => {
    // Given sessions with each admin flag.
    // Then the admin items follow the flags.
    expect(adminItems(session(false, false))).toEqual([]);
    expect(pairs(adminItems(session(true, false)))).toEqual(adminPages);
    expect(pairs(adminItems(session(false, true)))).toEqual(aiPage);
    expect(adminItems(session(true, true)).map(item => item.name)).toEqual(["orgChart", "users", "organisationAI"]);
  });

  it("groups types by category in response order and omits empty groups", () => {
    // Given a presentation listing objects, an event and a document out of category order.
    const presentation: Presentation = presentationSchema.parse({link_types: {}, object_types: {
      person: type("People"), case_record: type("Cases", "event"), organization: type("Organizations"),
      text: type("Texts", "document"), vehicle: type("Vehicles")}});
    // When the types are grouped.
    const groups = groupTypes(presentation);
    // Then objects, events and documents come in that order, each in response order.
    expect(groups.map(group => [group.category, group.heading, group.types.map(item => item.id)])).toEqual([
      ["object", "OBJECTS", ["person", "organization", "vehicle"]], ["event", "EVENTS", ["case_record"]],
      ["document", "DOCUMENTS", ["text"]]]);
    expect(groups[0]?.types[0]?.presentation.plural).toBe("People");
    // And empty groups and a missing presentation give nothing.
    expect(groupTypes(presentationSchema.parse({link_types: {}, object_types: {text: type("Texts", "document")}}))
      .map(group => group.heading)).toEqual(["DOCUMENTS"]);
    expect(groupTypes(null)).toEqual([]);
  });

  it("files an unconfigured type under its category", () => {
    // Given a type created later, which the server presents with the default object category, after the seed types.
    const presentation = presentationSchema.parse({link_types: {}, object_types: {
      person: type("People"), case_record: type("Cases", "event"), text: type("Texts", "document"), vessel: type("Vessels")}});
    // When the types are grouped.
    // Then it is listed last among the objects.
    expect(groupTypes(presentation)[0]?.types.map(item => item.id)).toEqual(["person", "vessel"]);
  });

  it("lists page links per session, admin pages only without a Team", () => {
    // Given sessions with and without a Team and admin flags.
    // Then the palette's page links follow them.
    expect(pairs(pageLinks(session(false, false)))).toEqual(teamPages);
    expect(pairs(pageLinks(session(true, true)))).toEqual([...teamPages, ...adminPages, ...aiPage]);
    expect(pairs(pageLinks(session(true, false, false)))).toEqual(adminPages);
    expect(pageLinks(session(false, false, false))).toEqual([]);
  });

  it("filters page links by the query ignoring case", () => {
    // Given the page links of an admin.
    const links = pageLinks(session(true, true));
    // Then a query keeps the labels containing it, ignoring case and surrounding spaces, and blank keeps all.
    expect(pairs(filterPages(links, "GRAP"))).toEqual([["Graph", "/graph"]]);
    expect(filterPages(links, " dash ").map(link => link.label)).toEqual(["Dashboard", "Summaries & dashboards"]);
    expect(filterPages(links, "  ")).toEqual(links);
    expect(filterPages(links, "zzz")).toEqual([]);
  });

  it("marks / only on the dashboard and other items by prefix", () => {
    // Given paths and item hrefs.
    // Then the dashboard is active only on /, and other items on themselves and their sub-paths.
    expect(isActive("/", "/")).toBe(true);
    expect(isActive("/graph", "/")).toBe(false);
    expect(isActive("/sources", "/sources")).toBe(true);
    expect(isActive("/sources/E1", "/sources")).toBe(true);
    expect(isActive("/sourcesx", "/sources")).toBe(false);
    expect(isActive("/admin/users", "/admin/org")).toBe(false);
  });

  it("persists pane and sidebar preferences with D3 keys, clamps and survives throwing storage", () => {
    // Given empty storage.
    const {values, storage} = memoryStorage();
    vi.stubGlobal("localStorage", storage);
    // Then the keys and defaults are D3's: open pane at 30%, unpinned sidebar.
    expect([PANE_OPEN_KEY, PANE_SIZE_KEY, SIDEBAR_PINNED_KEY])
      .toEqual(["ontograph:pane:open", "ontograph:pane:size", "ontograph:sidebar:pinned"]);
    expect([PANE_DEFAULT, PANE_MIN, PANE_MAX]).toEqual([30, 25, 60]);
    expect([readPaneOpen(), readPaneSize(), readSidebarPinned()]).toEqual([true, 30, false]);
    // When each preference is written.
    writePaneOpen(false); writeSidebarPinned(true); writePaneSize(42.25);
    // Then the stored values use "1"/"0" and a size with at most one decimal place.
    expect(values.get(PANE_OPEN_KEY)).toBe("0");
    expect(values.get(SIDEBAR_PINNED_KEY)).toBe("1");
    expect(values.get(PANE_SIZE_KEY)).toMatch(/^\d+(\.\d)?$/);
    expect(Number(values.get(PANE_SIZE_KEY))).toBe(42.3);
    expect([readPaneOpen(), readPaneSize(), readSidebarPinned()]).toEqual([false, 42.3, true]);
    writePaneOpen(true); writeSidebarPinned(false);
    expect([values.get(PANE_OPEN_KEY), values.get(SIDEBAR_PINNED_KEY)]).toEqual(["1", "0"]);
    // And sizes are clamped when written and when read, and a stored non-number reads as 30.
    writePaneSize(75); expect(Number(values.get(PANE_SIZE_KEY))).toBe(60);
    writePaneSize(10); expect(Number(values.get(PANE_SIZE_KEY))).toBe(25);
    for (const [stored, read] of [["70", 60], ["10", 25], ["33.3", 33.3], ["abc", 30], ["", 30]] as const) {
      values.set(PANE_SIZE_KEY, stored); expect(readPaneSize()).toBe(read);
    }
    // And any other open value reads as open.
    values.set(PANE_OPEN_KEY, "maybe"); expect(readPaneOpen()).toBe(true);
    values.set(SIDEBAR_PINNED_KEY, "yes"); expect(readSidebarPinned()).toBe(false);
    // When storage throws on every access.
    const fail = () => { throw new Error("storage blocked"); };
    vi.stubGlobal("localStorage", {getItem: fail, setItem: fail, removeItem: fail});
    // Then reads give the defaults and writes do not throw.
    expect([readPaneOpen(), readPaneSize(), readSidebarPinned()]).toEqual([true, 30, false]);
    expect(() => { writePaneOpen(false); writePaneSize(40); writeSidebarPinned(true); }).not.toThrow();
  });
});
