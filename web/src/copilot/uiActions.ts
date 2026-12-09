import { z } from "zod";
import { changeDraft, entityDraft, linkDraft, retireDraft, taskDraft } from "../proposals/proposalDraft";
import type { AnswerOrigin, ProposalDraft } from "../proposals/proposalDraft";
import { reviewHref } from "../review/reviewUrl";
import { href } from "../router/routes";
import { VIEW_KINDS } from "./viewContextContract";
import type { ViewKind } from "./viewContextContract";

export type ActionKind = "navigate" | "present" | "propose" | "ask";
export type RecordKind = "objects" | "links" | "evidence" | "proposals" | "object_types" | "link_types";
export type ParamSpec = {
  readonly name: string; readonly type: "id" | "ids" | "text"; readonly record: RecordKind | null;
  readonly required: boolean; readonly min: number; readonly max: number;
};
export type UiActionId = "open_entity" | "open_entities" | "open_compare" | "open_graph" | "open_review" | "open_source"
  | "graph_expand" | "graph_find_path" | "graph_filter_types" | "graph_select" | "propose_link" | "propose_entity"
  | "propose_change" | "propose_retire_link" | "propose_task" | "ask";
export type UiActionSpec = {
  readonly id: UiActionId; readonly kind: ActionKind; readonly capability: "member" | "team";
  readonly views: readonly ViewKind[]; readonly without_view: boolean; readonly params: readonly ParamSpec[];
};

const ID_MIN = 1;
const ID_MAX = 80;
const ALL: readonly ViewKind[] = VIEW_KINDS;
const ADMIN: readonly ViewKind[] = ["admin.org", "admin.users", "admin.team", "settings.ai"];
const ENTITY_VIEWS: readonly ViewKind[] = ["entities.list", "entities.detail", "entities.compare"];

const id = (name: string, record: RecordKind, required = true): ParamSpec =>
  ({ name, type: "id", record, required, min: ID_MIN, max: ID_MAX });
const ids = (name: string, record: RecordKind, min: number, max: number): ParamSpec =>
  ({ name, type: "ids", record, required: true, min, max });
const text = (name: string, required: boolean, min: number, max: number): ParamSpec =>
  ({ name, type: "text", record: null, required, min, max });

const action = (
  actionId: UiActionId, kind: ActionKind, views: readonly ViewKind[], params: readonly ParamSpec[],
  withoutView = views === ALL,
): UiActionSpec => ({
  id: actionId,
  kind,
  capability: kind === "propose" ? "team" : "member",
  views: VIEW_KINDS.filter(view => views.includes(view)),
  without_view: withoutView,
  params,
});

export const UI_ACTIONS: readonly UiActionSpec[] = [
  action("open_entity", "navigate", ALL, [id("object_id", "objects")]),
  action("open_entities", "navigate", ALL, [id("type_id", "object_types"), text("q", false, 1, 200)]),
  action("open_compare", "navigate", [...ENTITY_VIEWS, "graph"], [ids("object_ids", "objects", 2, 10)]),
  action("open_graph", "navigate", ALL, [ids("object_ids", "objects", 1, 10)]),
  action("open_review", "navigate", ALL, [id("proposal_id", "proposals", false)]),
  action("open_source", "navigate", ALL, [id("evidence_id", "evidence")]),
  action("graph_expand", "present", ["graph"], [id("object_id", "objects")]),
  action("graph_find_path", "present", ["graph"], [id("from_id", "objects"), id("to_id", "objects")]),
  action("graph_filter_types", "present", ["graph"], [ids("type_ids", "object_types", 1, 20)]),
  action("graph_select", "present", ["graph"], [ids("object_ids", "objects", 1, 10)]),
  action("propose_link", "propose", ["entities.detail", "entities.compare", "graph"],
    [id("source_id", "objects"), id("target_id", "objects"), id("link_type_id", "link_types", false)]),
  action("propose_entity", "propose", ENTITY_VIEWS, [id("type_id", "object_types", false)]),
  action("propose_change", "propose", ["entities.detail"], [id("object_id", "objects")]),
  action("propose_retire_link", "propose", ["entities.detail", "graph"], [id("link_id", "links")]),
  action("propose_task", "propose", ALL.filter(view => !ADMIN.includes(view)), [text("title", true, 1, 120)],
    true),
  action("ask", "ask", ALL, [text("question", true, 3, 300)]),
];

// Pydantic counts str length in code points, so these bounds do too.
const sized = (min: number, max: number) => z.string().refine(value => {
  const length = Array.from(value).length;
  return length >= min && length <= max;
}, { message: `Expected ${min}-${max} characters` });
const idSchema = sized(ID_MIN, ID_MAX);
const idList = (min: number, max: number) => z.array(idSchema).min(min).max(max)
  .refine(list => new Set(list).size === list.length, { message: "ids must be distinct" });
const objectParams = z.strictObject({ object_id: idSchema });
const objectListParams = z.strictObject({ object_ids: idList(1, 10) });
const endsDiffer = { message: "the two ends must differ" };

const PARAM_SCHEMAS = {
  open_entity: objectParams,
  open_entities: z.strictObject({ type_id: idSchema, q: sized(1, 200).optional() }),
  open_compare: z.strictObject({ object_ids: idList(2, 10) }),
  open_graph: objectListParams,
  open_review: z.strictObject({ proposal_id: idSchema.optional() }),
  open_source: z.strictObject({ evidence_id: idSchema }),
  graph_expand: objectParams,
  graph_find_path: z.strictObject({ from_id: idSchema, to_id: idSchema })
    .refine(params => params.from_id !== params.to_id, endsDiffer),
  graph_filter_types: z.strictObject({ type_ids: idList(1, 20) }),
  graph_select: objectListParams,
  propose_link: z.strictObject({ source_id: idSchema, target_id: idSchema, link_type_id: idSchema.optional() })
    .refine(params => params.source_id !== params.target_id, endsDiffer),
  propose_entity: z.strictObject({ type_id: idSchema.optional() }),
  propose_change: objectParams,
  propose_retire_link: z.strictObject({ link_id: idSchema }),
  propose_task: z.strictObject({
    title: sized(1, 120).refine(title => title.trim() !== "", { message: "title must not be blank" })
      .transform(title => title.trim()),
  }),
  ask: z.strictObject({ question: sized(3, 300) }),
} as const;

export type StepParams = { readonly [K in UiActionId]: z.output<(typeof PARAM_SCHEMAS)[K]> };
export const ACTION_PARAMS: { readonly [K in UiActionId]: z.ZodType<StepParams[K]> } = PARAM_SCHEMAS;

export type UiStep = {
  [K in UiActionId]: { readonly action: K; readonly label: string; readonly params: StepParams[K] }
}[UiActionId];
export type StepInput = { readonly label: string; readonly action: string; readonly params: unknown };

export const STEP_UNAVAILABLE = "That step is no longer available.";

const SPECS: ReadonlyMap<string, UiActionSpec> = new Map(UI_ACTIONS.map(spec => [spec.id, spec]));

export function parseStep(input: StepInput): UiStep | null {
  const spec = SPECS.get(input.action);
  if (!spec) return null;
  const parsed = ACTION_PARAMS[spec.id].safeParse(input.params);
  if (!parsed.success) return null;
  return { action: spec.id, label: input.label, params: parsed.data } as UiStep;
}

export function kindOf(actionId: UiActionId): ActionKind {
  const spec = SPECS.get(actionId);
  if (!spec) throw new TypeError(`Unknown action: ${actionId}`);
  return spec.kind;
}

type Step<K extends UiActionId> = Extract<UiStep, { readonly action: K }>;

export function navigateHref(
  step: Step<"open_entities" | "open_compare" | "open_graph" | "open_review" | "open_source">,
): string {
  switch (step.action) {
    case "open_entities": return href("entities", { type: step.params.type_id, q: step.params.q });
    case "open_compare": return href("compare", { ids: step.params.object_ids });
    case "open_graph": return href("graph", { seed: step.params.object_ids });
    case "open_review":
      return step.params.proposal_id ? reviewHref("all", step.params.proposal_id) : href("review");
    case "open_source": return href("source", { evidenceId: step.params.evidence_id });
  }
}

export function graphSeed(
  step: Step<"graph_expand" | "graph_find_path" | "graph_filter_types" | "graph_select">,
): readonly string[] {
  switch (step.action) {
    case "graph_expand": return [step.params.object_id];
    case "graph_find_path": return [step.params.from_id, step.params.to_id];
    case "graph_filter_types": return [];
    case "graph_select": return step.params.object_ids;
  }
}

function draftFor(step: Step<`propose_${string}` & UiActionId>): ProposalDraft {
  switch (step.action) {
    case "propose_link":
      return linkDraft({ id: step.params.source_id }, { id: step.params.target_id }, step.params.link_type_id);
    case "propose_entity": return entityDraft(step.params.type_id);
    case "propose_change": return changeDraft({ id: step.params.object_id });
    case "propose_retire_link": return retireDraft({ id: step.params.link_id });
    case "propose_task": return taskDraft(step.params.title);
  }
}

export function proposeDraft(step: Extract<UiStep, { action: `propose_${string}` }>, origin?: AnswerOrigin): ProposalDraft {
  const draft = draftFor(step);
  return origin ? { ...draft, origin } : draft;
}
