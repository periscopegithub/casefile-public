import { z } from "zod";
import { VIEW_KINDS, viewContextSchema } from "../copilot/viewContextContract";
import { analyticalContextSchema } from "./analyticalContracts";
import { runSchema } from "./runContracts";

export const conversationSchema = z.object({
  id: z.string(),
  title: z.string(),
  created_at: z.string(),
  updated_at: z.string(),
});
export const conversationsSchema = z.array(conversationSchema).max(100);
export const chatObjectSchema = z.object({ id: z.string(), name: z.string() });
export const askedFromSchema = z.object({ view: z.enum(VIEW_KINDS), title: z.string().max(120), object_count: z.number().int().nonnegative() });
export const chatTurnSchema = z.object({
  id: z.string(),
  sequence: z.number().int().nonnegative(),
  selected_objects: z.array(chatObjectSchema),
  related_objects: z.array(chatObjectSchema),
  run: runSchema,
  failure_code: z.string().nullable().default(null),
  source: z.object({ relation: z.enum(["edit", "regenerate"]), turn_id: z.string(), sequence: z.number().int().nullable() })
    .nullable().default(null),
  asked_from: askedFromSchema.nullable().default(null),
});
export const hiddenTurnSchema = z.object({
  id: z.string(),
  sequence: z.number().int().nonnegative(),
  hidden: z.literal(true),
  notice: z.string().min(1),
});
export const conversationTurnSchema = z.union([hiddenTurnSchema, chatTurnSchema]);
export const conversationDetailSchema = z.object({
  conversation: conversationSchema,
  turns: z.array(conversationTurnSchema),
  last_sequence: z.number().int().nonnegative().default(0),
});
export const turnPayloadSchema = z.object({
  question: z.string().trim().min(3).max(2000),
  mode: z.enum(["evidence_search", "personal"]),
  selected_ids: z.array(z.string()).max(5),
  analytical_context: analyticalContextSchema.nullable(),
  source_turn_id: z.string().optional(),
  source_relation: z.enum(["edit", "regenerate"]).optional(),
  view: viewContextSchema.optional(),
});
export const turnRequestSchema = turnPayloadSchema.extend({ request_id: z.uuid() });
export type Conversation = z.infer<typeof conversationSchema>;
export type ConversationDetail = z.infer<typeof conversationDetailSchema>;
export type ChatTurn = z.infer<typeof chatTurnSchema>;
export type HiddenTurn = z.infer<typeof hiddenTurnSchema>;
export type ConversationTurn = z.infer<typeof conversationTurnSchema>;
export type TurnPayload = z.infer<typeof turnPayloadSchema>;
export type AskedFrom = z.infer<typeof askedFromSchema>;

export const isHiddenTurn = (turn: ConversationTurn): turn is HiddenTurn => "hidden" in turn;

export function turnPayloadKey(payload: TurnPayload): string {
  return JSON.stringify({ question: payload.question.trim(), mode: payload.mode, selected_ids: payload.selected_ids,
    analytical_context: payload.analytical_context ?? null, source_turn_id: payload.source_turn_id ?? null,
    source_relation: payload.source_relation ?? null, view: payload.view ?? null });
}
