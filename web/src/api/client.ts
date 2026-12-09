import ky, { HTTPError } from "ky";
import type { KyInstance } from "ky";
import { z } from "zod";
import { artifactReleaseId } from "../release";

export const ACCOUNT_NOT_SET_UP = "Your account isn't set up in Ontograph. Ask a system admin.";
export const NO_TEAM = "Ask a system admin to assign you to a Team.";
export type IdentityRefusal = typeof ACCOUNT_NOT_SET_UP | typeof NO_TEAM;

type IdentityListener = (sentence: IdentityRefusal, token: string) => void;
const identityListeners = new Set<IdentityListener>();

export function onIdentityRefusal(listener: IdentityListener): () => void {
  identityListeners.add(listener);
  return () => { identityListeners.delete(listener); };
}

export function reportIdentityRefusal(detail: unknown, token: string): void {
  if (detail !== ACCOUNT_NOT_SET_UP && detail !== NO_TEAM) return;
  for (const listener of [...identityListeners]) listener(detail, token);
}

const errorBodies = new WeakMap<Response, unknown>();

async function errorBody(response: Response): Promise<unknown> {
  if (errorBodies.has(response)) return errorBodies.get(response);
  try {
    return await response.clone().json() as unknown;
  } catch {
    return null;
  }
}

async function reportRefusal(response: Response, token: string): Promise<void> {
  if (response.status !== 403) return;
  const detail = z.object({ detail: z.unknown() }).safeParse(await errorBody(response));
  if (detail.success) reportIdentityRefusal(detail.data.detail, token);
}

async function keepErrorBody(error: HTTPError): Promise<HTTPError> {
  errorBodies.set(error.response, await errorBody(error.response));
  return error;
}

export function api(token: string): KyInstance {
  const release = artifactReleaseId();
  return ky.create({
    prefixUrl: "/api",
    timeout: 20000,
    retry: 0,
    headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(release ? { "X-Casefile-Release": release } : {}) },
    hooks: {
      afterResponse: [async (_request, _options, response) => { await reportRefusal(response, token); }],
      beforeError: [keepErrorBody],
    },
  });
}

export async function errorMessage(error: unknown): Promise<string> {
  if (error instanceof HTTPError) {
    // Read a copy so the dialog and the workspace banner can both describe the same failure.
    const raw = await errorBody(error.response);
    const detail = z.object({ detail: z.string() }).safeParse(raw);
    if (detail.success) return detail.data.detail;
    const located = z.object({ detail: z.object({ path: z.string(), message: z.string() }) }).safeParse(raw);
    if (located.success) return `${located.data.detail.path}: ${located.data.detail.message}`;
    const listed = z.object({ detail: z.array(z.object({ loc: z.array(z.union([z.string(), z.number()])), msg: z.string() })).min(1) })
      .safeParse(raw);
    const first = listed.success ? listed.data.detail[0] : undefined;
    if (first) return `${first.loc.filter(part => part !== "body").join(".")}: ${first.msg}`;
    return `Request failed (${error.response.status})`;
  }
  return error instanceof Error ? error.message : "Unexpected request failure";
}
