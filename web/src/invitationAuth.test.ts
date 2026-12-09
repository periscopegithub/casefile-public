import { afterEach, describe, expect, it, vi } from "vitest";
import { createInvitationAuth } from "./invitationAuth";
import type { Config } from "./api/contracts";
import { z } from "zod";

const config: Config = { auth_mode: "supabase", supabase_url: "https://auth.example.test",
  supabase_publishable_key: "synthetic-public-key", ai_available: false,
  deployment_profile: "local", connection_console_url: null, release_id: null, qa: false };
const user = { id: "synthetic-user", email: "invited@example.test", aud: "authenticated",
  app_metadata: {}, user_metadata: {}, created_at: "2026-01-01T00:00:00Z" };
function credentials(exp = 4102444800) {
  const encode = (value: unknown) => btoa(JSON.stringify(value)).replaceAll("=", "")
    .replaceAll("+", "-").replaceAll("/", "_");
  return { type: "invite", refresh_token: "synthetic-refresh",
    access_token: `${encode({ alg: "HS256", typ: "JWT" })}.${encode({ exp, sub: user.id })}.c2lnbmF0dXJl` } as const;
}
afterEach(() => { vi.unstubAllGlobals(); });

describe("installed Supabase setup adapter", () => {
  it("validates and updates through SDK auth APIs using only memory storage", async () => {
    const storage = { getItem: vi.fn(() => { throw new Error("persistent storage forbidden"); }),
      setItem: vi.fn(() => { throw new Error("persistent storage forbidden"); }), removeItem: vi.fn() };
    vi.stubGlobal("localStorage", storage);
    const requests: { url: string; method: string; body: unknown }[] = [];
    vi.stubGlobal("fetch", vi.fn<typeof fetch>(async (input, init) => {
      const url = String(input);
      requests.push({ url, method: init?.method ?? "GET", body: init?.body });
      if (url.includes("/logout")) return new Response(null, { status: 204 });
      return Response.json(user);
    }));
    const auth = createInvitationAuth(config);
    expect(await auth.validate(credentials())).toBe(user.email);
    expect(await auth.updatePassword("synthetic-password")).toBe(true);
    await auth.clear();
    expect(await auth.updatePassword("another-password")).toBe(false);
    const updates = requests.filter(request => request.method === "PUT");
    expect(updates).toHaveLength(1);
    expect(updates[0]?.url).toBe("https://auth.example.test/auth/v1/user");
    const body = updates[0]?.body;
    expect(typeof body).toBe("string");
    if (typeof body === "string") {
      expect(z.object({ password: z.string() }).parse(JSON.parse(body))).toEqual({ password: "synthetic-password" });
    }
    expect(requests.some(request => request.url.includes("/logout?scope=local"))).toBe(true);
    expect(storage.setItem).not.toHaveBeenCalled();
    expect(storage.getItem).not.toHaveBeenCalled();
  });
  it("returns no account for a revoked link without surfacing provider error text", async () => {
    vi.stubGlobal("fetch", vi.fn<typeof fetch>(async () => Response.json(
      { message: "synthetic-access secret diagnostic", code: "bad_jwt" }, { status: 401 })));
    const auth = createInvitationAuth(config);
    expect(await auth.validate(credentials())).toBeNull();
    await auth.clear();
  });
  it("rejects a missing server-verified email", async () => {
    vi.stubGlobal("fetch", vi.fn<typeof fetch>(async () => Response.json({ ...user, email: undefined })));
    const auth = createInvitationAuth(config);
    expect(await auth.validate(credentials())).toBeNull();
    await auth.clear();
  });
  it("rejects an expired session when refresh is refused", async () => {
    const fetch = vi.fn<typeof globalThis.fetch>(async () => Response.json(
      { message: "expired synthetic-refresh", code: "refresh_token_not_found" }, { status: 400 }));
    vi.stubGlobal("fetch", fetch);
    const auth = createInvitationAuth(config);
    expect(await auth.validate(credentials(1))).toBeNull();
    expect(String(fetch.mock.calls[0]?.[0])).toContain("/token?grant_type=refresh_token");
    await auth.clear();
  });
  it("keeps local development setup offline", async () => {
    const fetch = vi.fn<typeof globalThis.fetch>();
    vi.stubGlobal("fetch", fetch);
    const auth = createInvitationAuth({ ...config, auth_mode: "development" });
    expect(await auth.validate(credentials())).toBeNull();
    expect(await auth.updatePassword("synthetic-password")).toBe(false);
    await auth.clear();
    expect(fetch).not.toHaveBeenCalled();
  });
  it("drops the memory session even when server sign-out fails", async () => {
    const fetch = vi.fn<typeof globalThis.fetch>(async input => String(input).includes("/logout")
      ? Response.json({ message: "unavailable" }, { status: 500 }) : Response.json(user));
    vi.stubGlobal("fetch", fetch);
    const auth = createInvitationAuth(config);
    await auth.validate(credentials());
    await auth.clear();
    expect(await auth.updatePassword("another-password")).toBe(false);
    expect(fetch.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(false);
  });
  it("cannot restore a setup session after it has been discarded", async () => {
    const fetch = vi.fn<typeof globalThis.fetch>(async () => Response.json(user));
    vi.stubGlobal("fetch", fetch);
    const auth = createInvitationAuth(config);
    await auth.clear();
    expect(await auth.validate(credentials())).toBeNull();
    expect(fetch).not.toHaveBeenCalled();
  });
  it("discards a real SDK validation response after cancellation", async () => {
    let announce: () => void = () => undefined;
    const requested = new Promise<void>(resolve => { announce = resolve; });
    let respond: (response: Response) => void = () => undefined;
    const response = new Promise<Response>(resolve => { respond = resolve; });
    vi.stubGlobal("fetch", vi.fn<typeof fetch>(async input => {
      if (String(input).includes("/logout")) return new Response(null, { status: 204 });
      announce();
      return response;
    }));
    const auth = createInvitationAuth(config);
    const validation = auth.validate(credentials());
    await requested;
    const clearing = auth.clear();
    respond(Response.json(user));
    const [email] = await Promise.all([validation, clearing]);
    expect(email).toBeNull();
    expect(await auth.updatePassword("another-password")).toBe(false);
  });
});
