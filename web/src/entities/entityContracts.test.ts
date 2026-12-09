import {describe, expect, it} from "vitest";
import {cardDetail, compareReply, personPage} from "./entitiesTestSupport";
import {compareManySchema, entityCardSchema, entityPageSchema} from "./entityContracts";

describe("entity contracts", () => {
  it("parses an entities page with absent cells", () => {
    // Given the first page of people, where p05 has no nationality cell.
    const page = entityPageSchema.parse(personPage({page: 1, sort: null, order: "asc"}));
    // Then it parses with the cell absent.
    expect(page.items).toHaveLength(25);
    expect(page.items[4]?.cells["nationality"]).toBeUndefined();
    expect(page.items[0]?.cells["nationality"]).toEqual({value: "Singaporean", source_label: "ICA"});
    // And page 0 is rejected.
    expect(entityPageSchema.safeParse({items: [], total: 0, page: 0, per_page: 25}).success).toBe(false);
  });

  it("parses compare results with and without the pair", () => {
    // Given three ids and two ids.
    const three = compareManySchema.parse(compareReply(["p01", "p02", "p03"]));
    const two = compareManySchema.parse(compareReply(["p01", "p02"]));
    // Then three have no pair, two have one, and a null source date is accepted.
    expect(three.pair).toBeUndefined();
    expect(two.pair?.status).toBe("found");
    expect(three.rows[1]?.values[0]?.source_date).toBeNull();
    expect(three.rows[1]?.values[1]?.source_date).toBe("2024-01-02");
    // And more than 100 common neighbours are rejected.
    const many = Array.from({length: 101}, (_, index) => ({id: `o${index}`, type_id: "organization", name: `O ${index}`}));
    const pair = {status: "found", paths: [], common_neighbours: many, common_truncated: true};
    expect(compareManySchema.safeParse({objects: [], rows: [], pair}).success).toBe(false);
  });

  it("parses the object detail for the card and strips the rest", () => {
    // Given an object detail with extra keys.
    const card = entityCardSchema.parse(cardDetail("p01"));
    // Then the extra keys are gone and the card fields are kept.
    expect(Object.keys(card).sort()).toEqual(["definition", "link_types", "links", "object", "source_labels"]);
    expect(card.object.property_sources["dateOfBirth"]).toBe("seed-spf");
    // When the optional source fields are missing.
    const detail = cardDetail("p02") as {object: Record<string, unknown>} & Record<string, unknown>;
    const {name_source_id: _name, property_sources: _sources, ...object} = detail.object;
    const {source_labels: _labels, ...rest} = detail;
    const bare = entityCardSchema.parse({...rest, object});
    // Then they default to empty values.
    expect(bare.object.name_source_id).toBe("");
    expect(bare.object.property_sources).toEqual({});
    expect(bare.source_labels).toEqual({});
  });
});
