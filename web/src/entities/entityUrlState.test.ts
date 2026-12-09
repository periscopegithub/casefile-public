import {describe, expect, it} from "vitest";
import {presentationSchema} from "../api/contracts";
import type {Presentation} from "../api/contracts";
import {presentation as fixture} from "./entitiesTestSupport";
import {
  cleanQuery, entityListParsers, firstType, listView, nextSort, PAGE_SIZE, pageCount, pageParser, queryBody,
  resolveListState, shownRange, sortableKeys,
} from "./entityUrlState";
import type {ListState, RawListState} from "./entityUrlState";

const presentation: Presentation = presentationSchema.parse(fixture);
const raw = (overrides: Partial<RawListState> = {}): RawListState =>
  ({type: "", q: "", sort: "", order: "asc", page: 1, ...overrides});
const state = (overrides: Partial<ListState> = {}): ListState =>
  ({type: "person", q: "", sort: null, order: "asc", page: 1, ...overrides});

describe("entity list URL state", () => {
  it("parses page numbers strictly and falls back to page 1", () => {
    // Given the page parser.
    // When valid page numbers are parsed.
    // Then they become numbers.
    expect(pageParser.parse("1")).toBe(1);
    expect(pageParser.parse("2")).toBe(2);
    expect(pageParser.parse("10000")).toBe(10000);
    // And anything else is rejected, so the page falls back to its default 1.
    for (const bad of ["0", "-1", "2abc", "1e3", "10001", "", " 2"]) expect(pageParser.parse(bad), bad).toBeNull();
    expect(entityListParsers.page.defaultValue).toBe(1);
    expect(PAGE_SIZE).toBe(25);
  });

  it("resolves a missing or unknown type to the first object tab", () => {
    // Given the fixture presentation, where meeting (an event) is listed before phone (an object).
    // Then the first tab is the first object type.
    expect(firstType(presentation)).toBe("person");
    // Given a presentation whose first entry is an event type and second an object type.
    const types = presentationSchema.parse({object_types: {
      meeting: (fixture as {object_types: Record<string, unknown>}).object_types["meeting"],
      phone: (fixture as {object_types: Record<string, unknown>}).object_types["phone"],
    }, link_types: {}});
    // Then the first tab is still the object type.
    expect(firstType(types)).toBe("phone");
    // When an unknown, empty or known type is resolved.
    // Then unknown and empty become the first tab and a known type is kept.
    expect(resolveListState(raw({type: "nope"}), presentation).type).toBe("person");
    expect(resolveListState(raw(), presentation).type).toBe("person");
    expect(resolveListState(raw({type: "phone"}), presentation).type).toBe("phone");
  });

  it("keeps only sortable presentation columns as the sort", () => {
    // Given the person type with sortable name and nationality columns.
    expect([...sortableKeys(presentation, "person")].sort()).toEqual(["name", "nationality"]);
    // When sorts are resolved for person.
    const sortOf = (sort: string) => resolveListState(raw({type: "person", sort}), presentation).sort;
    // Then sortable columns are kept and anything else is no sort.
    expect(sortOf("nationality")).toBe("nationality");
    expect(sortOf("name")).toBe("name");
    expect(sortOf("dateOfBirth")).toBeNull();
    expect(sortOf("carrier")).toBeNull();
    expect(sortOf("")).toBeNull();
  });

  it("toggles the order on the same key and starts a new key ascending", () => {
    // Given list states with and without a sort.
    // When a header is clicked.
    // Then the same key flips its order and any other key starts ascending.
    expect(nextSort(state({sort: "nationality", order: "asc"}), "nationality")).toEqual({sort: "nationality", order: "desc"});
    expect(nextSort(state({sort: "nationality", order: "desc"}), "nationality")).toEqual({sort: "nationality", order: "asc"});
    expect(nextSort(state({sort: "nationality", order: "desc"}), "name")).toEqual({sort: "name", order: "asc"});
    expect(nextSort(state({sort: null, order: "desc"}), "name")).toEqual({sort: "name", order: "asc"});
  });

  it("builds the query body with 25 per page and a clean query", () => {
    // Given the acceptance URL state.
    const resolved = resolveListState(raw({type: "person", q: "ta\u0000n", sort: "nationality", order: "desc", page: 2}),
      presentation);
    // When the body is built.
    const body = queryBody({...resolved, type: "person"});
    // Then it has every key in order, 25 per page and the NUL removed.
    expect(body).toEqual({type_id: "person", q: "tan", sort: "nationality", order: "desc", page: 2, per_page: 25});
    expect(Object.keys(body)).toEqual(["type_id", "q", "sort", "order", "page", "per_page"]);
    // And a long query keeps its first 200 code points, astral characters counted once, without trimming.
    expect(cleanQuery("\u{1F600}".repeat(250))).toBe("\u{1F600}".repeat(200));
    expect(Array.from(cleanQuery(`a${"\u{1F600}".repeat(249)}`))).toHaveLength(200);
    expect(cleanQuery("  tan ")).toBe("  tan ");
  });

  it("counts pages and the shown range", () => {
    // Given totals and pages.
    // Then the page count is at least 1 at 25 per page and the range is 1-based.
    expect(pageCount(0)).toBe(1);
    expect(pageCount(25)).toBe(1);
    expect(pageCount(26)).toBe(2);
    expect(pageCount(40)).toBe(2);
    expect(shownRange(2, 15)).toEqual({start: 26, end: 40});
    expect(shownRange(1, 25)).toEqual({start: 1, end: 25});
  });

  it("builds the entities.list snapshot with the visible rows and the checked ids", () => {
    // Given the acceptance state, two visible rows and one checked row.
    const listed = state({q: "tan", sort: "nationality", order: "desc", page: 2});
    // When the snapshot is built.
    // Then it names the plural type, the state, the rows on screen and the checked ids.
    expect(listView(listed, presentation, ["p15", "p14"], ["p15"])).toEqual({view: "entities.list",
      title: "Entities · People", type_id: "person", query: "tan", sort: "nationality", order: "desc", page: 2,
      object_ids: ["p15", "p14"], selection_ids: ["p15"]});
    // And without a sort the order is null, and without a presentation the title is plain.
    expect(listView(state({order: "desc"}), presentation, [], [])).toEqual({view: "entities.list",
      title: "Entities · People", type_id: "person", query: "", sort: null, order: null, page: 1, object_ids: [],
      selection_ids: []});
    expect(listView(state(), null, [], []).title).toBe("Entities");
  });
});
