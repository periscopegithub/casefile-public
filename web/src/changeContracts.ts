import { z } from "zod";

export const feedTopicSchema = z.enum(["records", "workspace", "jobs", "markings", "types", "actions", "triggers"]);
export const feedRecordSchema = z.object({
  kind: z.enum(["object", "link", "assertion"]),
  id: z.string(),
  operation: z.enum(["created", "updated", "deleted", "restored"]),
});
export const feedEntrySchema = z.object({
  at: z.string(),
  actor: z.string(),
  cause: z.object({ kind: z.string(), id: z.string().nullable().default(null) }),
  topics: z.array(feedTopicSchema),
  records: z.array(feedRecordSchema).default([]),
  more_records: z.boolean().default(false),
  proposals: z.array(z.string()).default([]),
  jobs: z.array(z.string()).default([]),
});
export const feedPageSchema = z.object({ entries: z.array(feedEntrySchema), cursor: z.string(), more: z.boolean().default(false) });
export const feedHistoryPageSchema = z.object({ entries: z.array(feedEntrySchema), older: z.string().nullable().default(null) });
export const feedCursorSchema = z.object({ cursor: z.string() });

export type FeedTopic = z.infer<typeof feedTopicSchema>;
export type FeedRecord = z.infer<typeof feedRecordSchema>;
export type FeedEntry = z.infer<typeof feedEntrySchema>;
export type FeedPage = z.infer<typeof feedPageSchema>;
export type FeedHistoryPage = z.infer<typeof feedHistoryPageSchema>;
