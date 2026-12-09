import { afterEach, describe, expect, it, vi } from "vitest";
import { createInvitationFlow } from "./invitationFlow";

afterEach(() => { vi.unstubAllGlobals(); vi.resetModules(); });

describe("startup callback capture", () => {
  it("scrubs at module evaluation before config/render work and consumes credentials once", async () => {
    vi.resetModules();
    let href = "https://casefile.test/#access_token=synthetic-access&refresh_token=synthetic-refresh&type=invite";
    const replaceState = vi.fn((_data: unknown, _unused: string, url: string) => { href = `https://casefile.test${url}`; });
    vi.stubGlobal("window", { location: { get href() { return href; } }, history: { replaceState } });
    const bootstrap = await import("./invitationBootstrap");
    expect(href).toBe("https://casefile.test/");
    expect(replaceState).toHaveBeenCalledOnce();
    const create = vi.fn((link: Parameters<typeof createInvitationFlow>[0]) => createInvitationFlow(link, {
      auth: { validate: async () => "invited@example.test", updatePassword: async () => true,
        clear: async () => undefined },
    }));
    const first = bootstrap.invitationAtStartup(create);
    expect(bootstrap.invitationAtStartup(create)).toBe(first);
    expect(create).toHaveBeenCalledOnce();
    bootstrap.finishInvitation();
    expect(bootstrap.invitationAtStartup(create)).toBeNull();
  });
});
