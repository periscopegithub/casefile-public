import { z } from "zod";

export const configSchema = z.object({
  auth_mode: z.enum(["supabase", "development"]),
  supabase_url: z.string(),
  supabase_publishable_key: z.string(),
  ai_available: z.boolean(),
  deployment_profile: z.enum(["local", "preproduction", "preproduction_console"]).default("local"),
  connection_console_url: z.string().nullable().default(null),
  release_id: z.string().nullable().default(null),
  qa: z.boolean().default(false),
});

export const teamFunctionSchema = z.enum(["read", "read_approve", "global_approver"]);
export const sessionSchema = z.object({
  user: z.object({ staff_id: z.string(), display_name: z.string(), is_admin: z.boolean() }),
  // The key is required: a Team-less user gets an explicit null (Task 12 §6).
  team: z.object({ id: z.string(), label: z.string(), function: teamFunctionSchema }).nullable(),
  ai_admin: z.boolean(),
});

export const presentationColumnSchema = z.object({ property: z.string(), label: z.string(), sortable: z.boolean() });
export const typePresentationSchema = z.object({
  label: z.string(),
  plural: z.string(),
  category: z.enum(["object", "event", "document"]),
  color: z.string().regex(/^#[0-9a-f]{6}$/),
  icon: z.string(),
  columns: z.array(presentationColumnSchema),
  search_fields: z.array(z.string()),
  display_field: z.string(),
});
export const presentationSchema = z.object({
  // Key order is the response order: registered types, file order first (Task 17 §8).
  object_types: z.record(z.string(), typePresentationSchema),
  link_types: z.record(z.string(), z.object({ label: z.string() })),
});

export const entityHitSchema = z.object({ id: z.string(), type_id: z.string(), name: z.string() });
export const entitySearchSchema = z.object({ items: z.array(entityHitSchema).max(40) });

export type Config = z.infer<typeof configSchema>;
export type TeamFunction = z.infer<typeof teamFunctionSchema>;
export type Session = z.infer<typeof sessionSchema>;
export type TypePresentation = z.infer<typeof typePresentationSchema>;
export type Presentation = z.infer<typeof presentationSchema>;
export type EntityHit = z.infer<typeof entityHitSchema>;
export type EntitySearch = z.infer<typeof entitySearchSchema>;
