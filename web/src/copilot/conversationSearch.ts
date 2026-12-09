import {z} from "zod";
import type {KyInstance} from "ky";
import {conversationSchema} from "../assistant/chatContracts";
import {runSchema} from "../assistant/runContracts";

export const conversationMatchSchema = z.object({
  conversation: conversationSchema,
  snippet: z.string().max(240),
  matched_field: z.enum(["title", "question", "answer"]),
  turn_id: z.string().nullable(),
  status: runSchema.shape.status.nullable(),
});
export type ConversationMatch = z.infer<typeof conversationMatchSchema>;

export async function searchConversations(client: KyInstance, query: string, signal: AbortSignal): Promise<readonly ConversationMatch[]> {
  const q = z.string().max(200).parse(query).trim();
  return z.array(conversationMatchSchema).max(100).parse(await client
    .get("conversations/search", {searchParams: {q}, signal}).json());
}
