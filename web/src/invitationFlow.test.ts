import { describe, expect, it, vi } from "vitest";
import { createInvitationFlow, type InvitationAuth } from "./invitationFlow";
import { captureInvitation } from "./invitation";

const link = captureInvitation({
  href: "https://casefile.test/#access_token=synthetic-access&refresh_token=synthetic-refresh&type=invite",
  replace: () => undefined,
});
function auth() {
  return {
    validate: vi.fn<InvitationAuth["validate"]>().mockResolvedValue("invited@example.test"),
    updatePassword: vi.fn<InvitationAuth["updatePassword"]>().mockResolvedValue(true),
    clear: vi.fn<InvitationAuth["clear"]>().mockResolvedValue(undefined),
  };
}
describe("isolated setup session", () => {
  it("validates once despite repeated startup and never publishes a workspace token", async () => {
    const service = auth();
    const flow = createInvitationFlow(link, { auth: service });
    await Promise.all([flow.start(), flow.start()]);
    expect(service.validate).toHaveBeenCalledOnce();
    expect(flow.getSnapshot()).toEqual({ kind: "ready", email: "invited@example.test", error: "" });
    expect(JSON.stringify(flow.getSnapshot())).not.toMatch(/synthetic-access|synthetic-refresh/);
  });
  it("rejects an expired or invalid session", async () => {
    const service = auth();
    service.validate.mockResolvedValue(null);
    const flow = createInvitationFlow(link, { auth: service });
    await flow.start();
    expect(flow.getSnapshot().kind).toBe("invalid");
    expect(service.clear).toHaveBeenCalledOnce();
    expect(service.updatePassword).not.toHaveBeenCalled();
  });
  it("accepts a server-validated account without a frontend email allowlist", async () => {
    const service = auth();
    service.validate.mockResolvedValue("another-invited@example.test");
    const flow = createInvitationFlow(link, { auth: service });
    await flow.start();
    expect(flow.getSnapshot()).toEqual({ kind: "ready", email: "another-invited@example.test", error: "" });
  });
  it("updates the password only after validation and clears the session on success", async () => {
    const service = auth();
    const flow = createInvitationFlow(link, { auth: service });
    await flow.submit("synthetic-password", "synthetic-password");
    expect(service.updatePassword).not.toHaveBeenCalled();
    await flow.start();
    await flow.submit("synthetic-password", "synthetic-password");
    expect(service.updatePassword).toHaveBeenCalledExactlyOnceWith("synthetic-password");
    expect(service.clear).toHaveBeenCalledOnce();
    expect(flow.getSnapshot()).toEqual({ kind: "complete" });
  });
  it("withholds network mutation for mismatched passwords", async () => {
    const service = auth();
    const flow = createInvitationFlow(link, { auth: service });
    await flow.start();
    await flow.submit("synthetic-password", "different-password");
    expect(service.updatePassword).not.toHaveBeenCalled();
    expect(flow.getSnapshot().kind).toBe("ready");
  });
  it("locks repeated submissions while saving", async () => {
    const service = auth();
    let finish: (success: boolean) => void = () => undefined;
    service.updatePassword.mockImplementation(() => new Promise(resolve => { finish = resolve; }));
    const flow = createInvitationFlow(link, { auth: service });
    await flow.start();
    const first = flow.submit("synthetic-password", "synthetic-password");
    await flow.submit("synthetic-password", "synthetic-password");
    expect(service.updatePassword).toHaveBeenCalledOnce();
    finish(true);
    await first;
    expect(flow.getSnapshot().kind).toBe("complete");
  });
  it("allows an explicit retry after a generic update failure", async () => {
    const service = auth();
    service.updatePassword.mockResolvedValueOnce(false);
    const flow = createInvitationFlow(link, { auth: service });
    await flow.start();
    await flow.submit("synthetic-password", "synthetic-password");
    expect(flow.getSnapshot().kind).toBe("ready");
    await flow.submit("another-password", "another-password");
    expect(flow.getSnapshot().kind).toBe("complete");
  });
  it("discards a session that validates after cancellation", async () => {
    const service = auth();
    let finish: (email: string) => void = () => undefined;
    service.validate.mockImplementation(() => new Promise(resolve => { finish = resolve; }));
    const flow = createInvitationFlow(link, { auth: service });
    const starting = flow.start();
    await flow.cancel();
    finish("invited@example.test");
    await starting;
    expect(flow.getSnapshot().kind).toBe("invalid");
    expect(service.clear).toHaveBeenCalledTimes(2);
    expect(service.updatePassword).not.toHaveBeenCalled();
  });
  it("survives StrictMode effect replay without duplicate validation or cancellation", async () => {
    const service = auth();
    const flow = createInvitationFlow(link, { auth: service });
    const detach = flow.attach();
    detach();
    const detachAgain = flow.attach();
    await flow.start();
    expect(service.validate).toHaveBeenCalledOnce();
    expect(service.clear).not.toHaveBeenCalled();
    expect(flow.getSnapshot().kind).toBe("ready");
    detachAgain();
    await Promise.resolve();
    expect(service.clear).toHaveBeenCalledOnce();
  });
  it("discards a password response that arrives after leaving setup", async () => {
    const service = auth();
    let finish: (success: boolean) => void = () => undefined;
    service.updatePassword.mockImplementation(() => new Promise(resolve => { finish = resolve; }));
    const flow = createInvitationFlow(link, { auth: service });
    await flow.start();
    const saving = flow.submit("synthetic-password", "synthetic-password");
    await flow.cancel();
    finish(true);
    await saving;
    expect(flow.getSnapshot().kind).toBe("invalid");
    expect(service.clear).toHaveBeenCalledTimes(2);
  });
  it("turns thrown validation errors into generic unavailable-link feedback", async () => {
    const service = auth();
    service.validate.mockRejectedValue(new Error("synthetic-access secret provider error"));
    const flow = createInvitationFlow(link, { auth: service });
    await flow.start();
    expect(flow.getSnapshot()).toEqual({ kind: "invalid" });
    expect(service.clear).toHaveBeenCalledOnce();
  });
  it("never contacts auth for malformed callbacks", async () => {
    const service = auth();
    const flow = createInvitationFlow({ kind: "invalid" }, { auth: service });
    await flow.start();
    expect(flow.getSnapshot().kind).toBe("invalid");
    expect(service.validate).not.toHaveBeenCalled();
  });
});
