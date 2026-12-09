import {describe, expect, it} from "vitest";
import {fieldId, resolvePath, slug} from "./fieldPaths";

describe("type editor form", () => {
  it("names new properties from their label and maps server paths to the nearest control", () => {
    expect(slug("Incoterm (2020 rules)")).toBe("incoterm_2020_rules");
    expect(slug("2nd Port of call")).toBe("nd_port_of_call");
    expect(slug("x".repeat(60))).toHaveLength(40);
    const known = new Set(["properties.2.kind", "properties.2.name", "implements.0", "allowed_pairs.1.source", "pattern"]);
    expect(resolvePath("definition.properties.2.kind", known)).toBe("properties.2.kind");
    expect(resolvePath("definition.allowed_pairs.1.source", known)).toBe("allowed_pairs.1.source");
    expect(resolvePath("definition.implements.0.version", known)).toBe("implements.0");
    expect(resolvePath("definition.pattern", known)).toBe("pattern");
    expect(resolvePath("definition", known)).toBe("");
    expect(fieldId("properties.2.kind")).toBe("type-properties-2-kind");
  });
});
