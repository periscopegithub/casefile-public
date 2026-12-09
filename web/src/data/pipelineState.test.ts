import {describe, expect, it} from "vitest";
import {compileMapping} from "./datasetMapping";
import {joinPipelineFixture, joinStepFixture} from "./dataFixtures";
import {pipelineStepsSchema, pipelineVersionSchema} from "./pipelineContracts";
import {emptyPipelineState, inspectPipeline, movePipelineStep, newPipelineStep, pipelineEditorReducer} from "./pipelineState";

const steps = pipelineStepsSchema.parse([{op: "trim", field: "name", output: "clean"}, {op: "uppercase", field: "clean", output: "display"}]);
const version = pipelineVersionSchema.parse({pipeline_id: "p1", version: 2, engine_version: "1", steps,
  request_id: "00000000-0000-4000-8000-000000000001", created_by: "editor", created_at: "now"});
const recipe = {source_id_field: "id", display_name_field: "display", properties: {}, ignored_fields: [], source: null, target: null};

describe("ordered pipeline state", () => {
  it("reports a forward reference when a consumer moves ahead of its producer", () => {
    // Given a consumer moved before the step that produces its input.
    const moved = movePipelineStep(steps, 1, -1);
    // When the recipe is inspected.
    const result = inspectPipeline(["id", "name"], moved);
    // Then the forward reference is a problem and the field is not available yet.
    expect(result.problems).toHaveLength(1);
    expect(result.fieldsBefore[0]).not.toContain("clean");
  });

  it("distinguishes consumed intermediates from final outputs", () => {
    // Given a trim feeding an uppercase.
    // Then the intermediate is consumed and the last output is final.
    expect(inspectPipeline(["id", "name"], steps)).toMatchObject({consumed: ["name", "clean"], finalOutputs: ["display"], problems: []});
  });

  it("clears immutable version selection when an ordered recipe changes", () => {
    // Given a selected immutable version.
    const selected = pipelineEditorReducer(emptyPipelineState, {type: "version", version});
    // When its steps are edited.
    const result = pipelineEditorReducer(selected, {type: "edit", steps: steps.slice(0, 1)});
    // Then the edit is a new draft of the same pipeline.
    expect(result.version).toBeNull();
    expect(result.pipelineId).toBe("p1");
  });

  it("clears the old recipe when another named pipeline is selected", () => {
    // Given a selected version, when another pipeline is chosen.
    const selected = pipelineEditorReducer(emptyPipelineState, {type: "version", version});
    // Then the old steps go.
    expect(pipelineEditorReducer(selected, {type: "pipeline", id: "p2"})).toEqual({pipelineId: "p2", version: null, steps: []});
  });

  it("clears steps when version selection is cleared", () => {
    // Given a selected version, when the selection is cleared.
    const selected = pipelineEditorReducer(emptyPipelineState, {type: "version", version});
    // Then the steps go and the pipeline stays.
    expect(pipelineEditorReducer(selected, {type: "version", version: null})).toEqual({pipelineId: "p1", version: null, steps: []});
  });

  it("rejects collisions with original identifiers", () => {
    // Given a step whose output overwrites an original field.
    // Then it is a problem.
    expect(inspectPipeline(["id", "name"], [{op: "trim", field: "name", output: "id"}]).problems).toHaveLength(1);
  });

  it("bounds recipes at twenty steps and rejects unknown expression fields", () => {
    // Given 21 steps, or a step with a key the engine does not know.
    // Then neither crosses the steps contract.
    expect(pipelineStepsSchema.safeParse(Array.from({length: 21}, () => steps[0])).success).toBe(false);
    expect(pipelineStepsSchema.safeParse([{op: "trim", field: "name", output: "clean", expression: "eval()"}]).success).toBe(false);
  });
});

describe("pipeline mapping", () => {
  it("allows an explicit consumed choice without recording it as ignored", () => {
    // Given consumed intermediates marked as consumed.
    const result = compileMapping({fields: ["id", "name", "clean", "display"], rawFields: ["id", "name"],
      consumedFields: ["name", "clean"], recipe, dispositions: {id: "identity", name: "consumed", clean: "consumed", display: "identity"}});
    // Then nothing is recorded as ignored.
    expect(result).toMatchObject({ok: true, recipe: {ignored_fields: [], display_name_field: "display"}});
  });

  it("rejects consumed disposition for an unconsumed final output", () => {
    // Given a final output marked as consumed.
    const result = compileMapping({fields: ["id", "name", "clean", "display"], rawFields: ["id", "name"],
      consumedFields: ["name", "clean"], recipe, dispositions: {id: "identity", name: "consumed", clean: "consumed", display: "consumed"}});
    // Then the mapping does not compile.
    expect(result.ok).toBe(false);
  });

  it("rejects a derived source identifier even when it is otherwise mapped", () => {
    // Given a derived field chosen as the source identifier.
    const result = compileMapping({fields: ["id", "display"], rawFields: ["id"], consumedFields: [],
      recipe: {...recipe, source_id_field: "display"}, dispositions: {id: "ignore", display: "identity"}});
    // Then the mapping does not compile.
    expect(result.ok).toBe(false);
  });
});

describe("join field ordering and recipe drafts", () => {
  const fields = ["account_id", "bank_id"];

  it("tracks joined fields as derived outputs and permits later transformations", () => {
    // Given a join followed by a step on its output.
    const joined = pipelineStepsSchema.parse([joinStepFixture, {op: "uppercase", field: "institution_name", output: "label"}]);
    // When the recipe is inspected.
    const result = inspectPipeline(fields, joined);
    // Then the joined fields are available after the join.
    expect(result).toMatchObject({problems: [], consumed: ["bank_id", "institution_name"], finalOutputs: ["institution_country", "label"]});
    expect(result.fieldsBefore[1]).toContain("institution_name");
  });

  it("blocks consumers moved ahead of the join", () => {
    // Given a consumer of a joined field moved before the join.
    const joined = pipelineStepsSchema.parse([joinStepFixture, {op: "trim", field: "institution_name", output: "label"}]);
    const result = inspectPipeline(fields, movePipelineStep(joined, 1, -1));
    // Then it is a problem.
    expect(result.problems).toHaveLength(1);
    expect(result.fieldsBefore[0]).not.toContain("institution_name");
  });

  it("rejects derived keys even when an earlier transformation produced them", () => {
    // Given a join on a derived key.
    const joined = pipelineStepsSchema.parse([{op: "trim", field: "bank_id", output: "clean_key"}, {...joinStepFixture, field: "clean_key"}]);
    // Then it is a problem.
    expect(inspectPipeline(fields, joined).problems).toHaveLength(1);
  });

  it.each(["account_id", "bank_id"])("protects raw field %s from joined output collisions", output => {
    // Given a joined output named like an original field.
    // Then it is a problem.
    expect(inspectPipeline(fields, [{...joinStepFixture, outputs: {country: output}}]).problems).toHaveLength(1);
  });

  it("rejects multiple joins and enforces combined working-field limits", () => {
    // Given two joins, or a join that takes the working fields past the limit.
    // Then each is a problem.
    expect(inspectPipeline(fields, [joinStepFixture, {...joinStepFixture, outputs: {country: "other"}}]).problems)
      .toContain("Use at most one join per recipe.");
    expect(inspectPipeline([...fields, ...Array.from({length: 98}, (_, i) => `raw${i}`)], [joinStepFixture]).problems).toHaveLength(2);
  });

  it("starts a left join without silently choosing a reference", () => {
    // Given a new join step.
    // Then it has no reference and no outputs yet.
    expect(newPipelineStep("join", "bank_id")).toEqual({op: "join", field: "bank_id", mode: "left",
      reference: {dataset_id: "", revision_id: ""}, outputs: {}});
  });

  it("blocks saved join recipes reused against a relationship target", () => {
    // Given a join recipe used for a relationship dataset.
    // Then it is a problem only there.
    expect(inspectPipeline(fields, [joinStepFixture], "relationship").problems).toEqual(["Join recipes require an object target dataset."]);
    expect(inspectPipeline(fields, [joinStepFixture], "object").problems).toEqual([]);
  });

  it("changing the pinned reference invalidates the saved recipe selection", () => {
    // Given a selected join version.
    const selected = pipelineEditorReducer(emptyPipelineState, {type: "version", version: joinPipelineFixture});
    // When its reference revision changes.
    const result = pipelineEditorReducer(selected, {type: "edit", steps: [{...joinStepFixture,
      reference: {dataset_id: "banks", revision_id: "banks-r2"}}]});
    // Then the selection is a new draft and the saved version is unchanged.
    expect(result.version).toBeNull();
    expect(result.steps[0]).toMatchObject({reference: {revision_id: "banks-r2"}});
    expect(joinPipelineFixture.steps[0]).toMatchObject({reference: {revision_id: "banks-r1"}});
  });
});
