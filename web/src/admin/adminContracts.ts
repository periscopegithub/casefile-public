import { z } from "zod";
import { teamFunctionSchema } from "../api/contracts";
import type { TeamFunction } from "../api/contracts";
import { DISPLAY_NAME_LENGTH, FIELD_LENGTH, STAFF_ID_FORMAT } from "./adminText";

export const FUNCTIONS: readonly TeamFunction[] = ["read", "read_approve", "global_approver"];
export const FUNCTION_LABELS: Readonly<Record<TeamFunction, string>> =
  { read: "Read only", read_approve: "Read and approve", global_approver: "Global approver" };
export const STAFF_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$/;
export const FIELD_MAX = 80;
export const DISPLAY_NAME_MAX = 120;

export const teamViewSchema = z.object({
  id: z.string(), parent_id: z.string().nullable(), label: z.string(),
  department: z.string(), market: z.string(), region: z.string(),
  function: teamFunctionSchema, active_members: z.number().int().min(0), version: z.number().int(),
  removed: z.boolean(), remove_refusal: z.string().nullable(),
});
export type TeamView = z.infer<typeof teamViewSchema>;
export type OrgTeam = TeamView & { readonly children: readonly OrgTeam[] };
export const orgTeamSchema: z.ZodType<OrgTeam> = teamViewSchema.extend({
  children: z.lazy(() => z.array(orgTeamSchema)),
});
export const orgChartSchema = z.object({ root: orgTeamSchema });
export type OrgChart = z.infer<typeof orgChartSchema>;

export const userTeamSchema = z.object({ id: z.string(), label: z.string(), removed: z.boolean() });
export const userViewSchema = z.object({
  staff_id: z.string(), display_name: z.string(), sign_in_email: z.string().nullable(),
  team: userTeamSchema.nullable(), is_admin: z.boolean(), active: z.boolean(), version: z.number().int(),
});
export const userListSchema = z.array(userViewSchema);
export type UserView = z.infer<typeof userViewSchema>;

export const sourceItemSchema = z.object({ id: z.string(), label: z.string() });
export const accessItemSchema = sourceItemSchema.extend({ checked: z.boolean() });
export const accessSectionSchema = z.object({ title: z.string(), items: z.array(accessItemSchema) });
export const teamAccessViewSchema = z.object({
  team: teamViewSchema, own_source: sourceItemSchema, sections: z.array(accessSectionSchema),
  access_version: z.number().int(),
});
export type SourceItem = z.infer<typeof sourceItemSchema>;
export type TeamAccessView = z.infer<typeof teamAccessViewSchema>;
export const replicatePreviewSchema = z.object({
  was: z.array(sourceItemSchema), now: z.array(sourceItemSchema),
  added: z.array(sourceItemSchema), removed: z.array(sourceItemSchema), access_version: z.number().int(),
});
export type ReplicatePreview = z.infer<typeof replicatePreviewSchema>;
export type ReplicateMode = "parent" | "children";
export const warningsSchema = z.array(z.string());

export type CreateTeam = { readonly parent_id: string; readonly department: string; readonly market: string;
  readonly region: string; readonly function: TeamFunction };
export type UpdateTeam = { readonly expected_version: number; readonly department?: string; readonly market?: string;
  readonly region?: string; readonly function?: TeamFunction; readonly parent_id?: string };
export type CreateUser = { readonly staff_id: string; readonly display_name: string; readonly sign_in_email: string | null;
  readonly team_id: string | null; readonly is_admin: boolean };
export type UpdateUser = { readonly expected_version: number; readonly display_name?: string;
  readonly sign_in_email?: string | null; readonly team_id?: string | null; readonly is_admin?: boolean;
  readonly active?: boolean };
export type SetAccess = { readonly expected_access_version: number; readonly source_ids: readonly string[] };

export function staffIdProblem(value: string): string | null {
  return STAFF_ID_PATTERN.test(value) ? null : STAFF_ID_FORMAT;
}

const length = (value: string) => [...value].length;

export function displayNameProblem(value: string): string | null {
  const size = length(value.trim());
  return size >= 1 && size <= DISPLAY_NAME_MAX ? null : DISPLAY_NAME_LENGTH;
}

export function teamFieldProblem(fields: { readonly department: string; readonly market: string;
  readonly region: string }): string | null {
  for (const name of ["department", "market", "region"] as const) {
    const size = length(fields[name].trim());
    if (size < 1 || size > FIELD_MAX) return FIELD_LENGTH[name];
  }
  return null;
}
