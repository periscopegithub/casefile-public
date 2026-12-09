import type { KyInstance } from "ky";
import { errorMessage } from "../api/client";
import {
  replicatePreviewSchema, teamAccessViewSchema, teamViewSchema, userViewSchema,
} from "./adminContracts";
import type {
  CreateTeam, CreateUser, ReplicateMode, ReplicatePreview, SetAccess, TeamAccessView, TeamView, UpdateTeam, UpdateUser,
  UserView,
} from "./adminContracts";
import { WRITE_FAILED } from "./adminText";

export const adminPaths = {
  org: "admin/org", users: "admin/users", teams: "admin/teams",
  team: (teamId: string) => `admin/teams/${encodeURIComponent(teamId)}`,
  access: (teamId: string) => `admin/teams/${encodeURIComponent(teamId)}/access`,
  replicate: (teamId: string) => `admin/teams/${encodeURIComponent(teamId)}/access/replicate`,
  warnings: (teamId: string) => `admin/teams/${encodeURIComponent(teamId)}/warnings`,
  user: (staffId: string) => `admin/users/${encodeURIComponent(staffId)}`,
} as const;

export type Failure = { readonly status: number | null; readonly message: string };

// ky is imported for its types only, so an HTTPError is recognised by the response it carries.
function responseOf(cause: unknown): Response | null {
  if (typeof cause !== "object" || cause === null || !("response" in cause)) return null;
  return cause.response instanceof Response ? cause.response : null;
}

export async function adminFailure(cause: unknown): Promise<Failure> {
  const response = responseOf(cause);
  if (response === null) return { status: null, message: WRITE_FAILED };
  return { status: response.status, message: await errorMessage(cause) };
}

export async function createTeam(api: KyInstance, body: CreateTeam): Promise<TeamView> {
  return teamViewSchema.parse(await api.post(adminPaths.teams, { json: body }).json());
}

export async function updateTeam(api: KyInstance, teamId: string, body: UpdateTeam): Promise<TeamView> {
  return teamViewSchema.parse(await api.patch(adminPaths.team(teamId), { json: body }).json());
}

export async function removeTeam(api: KyInstance, teamId: string, expectedVersion: number): Promise<TeamView> {
  const raw: unknown = await api.delete(adminPaths.team(teamId), { searchParams: { expected_version: expectedVersion } })
    .json();
  return teamViewSchema.parse(raw);
}

export async function createUser(api: KyInstance, body: CreateUser): Promise<UserView> {
  return userViewSchema.parse(await api.post(adminPaths.users, { json: body }).json());
}

export async function updateUser(api: KyInstance, staffId: string, body: UpdateUser): Promise<UserView> {
  return userViewSchema.parse(await api.patch(adminPaths.user(staffId), { json: body }).json());
}

export async function setAccess(api: KyInstance, teamId: string, body: SetAccess): Promise<TeamAccessView> {
  return teamAccessViewSchema.parse(await api.put(adminPaths.access(teamId), { json: body }).json());
}

export async function replicate(api: KyInstance, teamId: string, mode: ReplicateMode): Promise<ReplicatePreview> {
  return replicatePreviewSchema.parse(await api.post(adminPaths.replicate(teamId), { json: { mode } }).json());
}
