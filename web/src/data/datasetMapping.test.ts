import {describe, expect, it} from "vitest";
import {datasetTypesSchema} from "./datasetContracts";
import {compileMapping, dispositionsFor, mappableProperties, sameMapping, typeChoices, uploadContentType, uploadProblem} from "./datasetMapping";
import {pipelineTypesFixture} from "./dataFixtures";

describe("dataset mapping boundary", () => {
  it("recognizes saved mappings despite database property-key ordering", () => {
    // Given a saved recipe whose JSON keys were reordered in storage.
    const first = {source_id_field: "id", display_name_field: "name", properties: {nationality: "nationality", metadata: "properties"},
      ignored_fields: ["note", "unused"], source: null, target: null};
    const reordered = {...first, properties: {metadata: "properties", nationality: "nationality"}, ignored_fields: ["unused", "note"]};
    // When the working recipe is compared to its saved version.
    const equal = sameMapping(first, reordered);
    // Then the existing mapping is reusable without creating a redundant version.
    expect(equal).toBe(true);
  });

  it("requires an explicit disposition for every source field", () => {
    // Given an object recipe with one unassigned field.
    const recipe = {source_id_field: "source_id", display_name_field: "display_name", properties: {}, ignored_fields: [],
      source: null, target: null};
    // When the recipe is compiled for the upload.
    const result = compileMapping({fields: ["source_id", "display_name", "note"], recipe, dispositions: {note: ""}});
    // Then approval preparation cannot proceed with silently discarded data.
    expect(result.ok).toBe(false);
  });

  it("reuses saved property and ignored-field dispositions", () => {
    // Given a previously saved mapping.
    const recipe = {source_id_field: "source_id", display_name_field: "display_name", properties: {metadata: "properties"},
      ignored_fields: ["note"], source: null, target: null};
    // When it is applied to a later file with an extra field.
    const result = dispositionsFor(["source_id", "display_name", "metadata", "note", "extra"], recipe);
    // Then the existing choices survive and the new field needs a choice.
    expect(result).toEqual({source_id: "identity", display_name: "identity", metadata: "property:properties", note: "ignore", extra: ""});
  });

  it("keeps endpoint fields consumed while preserving ignored original columns", () => {
    // Given a directed relationship mapping and its original source fields.
    const recipe = {source_id_field: "id", display_name_field: null, properties: {}, ignored_fields: [],
      source: {dataset_id: "people", field: "person"}, target: {dataset_id: "orgs", field: "org"}};
    // When explicit field choices are compiled.
    const result = compileMapping({fields: ["id", "person", "org", "note"], recipe,
      dispositions: {id: "identity", person: "identity", org: "identity", note: "ignore"}});
    // Then the endpoints keep their datasets and the note is explicitly ignored.
    expect(result).toMatchObject({ok: true, recipe: {source: recipe.source, target: recipe.target, ignored_fields: ["note"]}});
  });

  it.each(["data.zip", "script.exe", "https://host/data.csv", "../data.csv"])("rejects unsupported or path-like upload name %s", name => {
    // Given a local file name outside the accepted CSV/JSON boundary.
    const file = {name, size: 10};
    // When client-side upload checks run.
    const problem = uploadProblem(file);
    // Then no raw-file request should be made.
    expect(problem).not.toBe("");
  });

  it("accepts exactly two MiB but rejects a larger file", () => {
    // Given files at either side of the configured boundary.
    const maximum = 2 * 1024 * 1024;
    // When their upload eligibility is checked.
    const results = [uploadProblem({name: "people.csv", size: maximum}), uploadProblem({name: "people.json", size: maximum + 1})];
    // Then the inclusive limit is retained.
    expect(results[0]).toBe("");
    expect(results[1]).toBe("Choose a file no larger than 2 MiB.");
  });

  it("offers live properties of the dataset's type, including link properties, and never retired ones", () => {
    // Given types with a deprecated object property and typed link properties.
    // When the mapping form asks which properties a dataset may map.
    const objects = mappableProperties({kind: "object", type_id: "person", type_version: 1}, pipelineTypesFixture);
    const links = mappableProperties({kind: "relationship", type_id: "employed_by", type_version: 1}, pipelineTypesFixture);
    // Then deprecated properties are left out and relationship datasets get their link properties.
    expect(objects.map(property => property.name)).toEqual(["name", "nationality"]);
    expect(links.map(property => property.name)).toEqual(["since"]);
    // And a type version the registry does not hold offers nothing.
    expect(mappableProperties({kind: "object", type_id: "person", type_version: 2}, pipelineTypesFixture)).toEqual([]);
    expect(datasetTypesSchema.parse({object_types: [], link_types: [{id: "x", label: "X", status: "active",
      definition: {id: "x", version: 1, label: "X", allowed_pairs: []}}]}).link_types[0]?.definition.properties).toEqual([]);
  });

  it("offers only types that are not deprecated", () => {
    // Given an active and a deprecated object type, and an active link type.
    // When a new dataset asks which types it may hold.
    // Then the deprecated type is left out, with each label and version.
    expect(typeChoices(pipelineTypesFixture, "object")).toEqual([{id: "person", label: "Person", version: 1}]);
    expect(typeChoices(pipelineTypesFixture, "relationship")).toEqual([{id: "employed_by", label: "Employed by", version: 1}]);
  });

  it("sends CSV and JSON uploads with their media types", () => {
    // Given CSV and JSON file names.
    // Then each is sent with its media type.
    expect(uploadContentType("a.CSV")).toBe("text/csv");
    expect(uploadContentType("people-v1.csv")).toBe("text/csv");
    expect(uploadContentType("a.json")).toBe("application/json");
  });
});
