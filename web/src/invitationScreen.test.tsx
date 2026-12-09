import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { InvitationScreen } from "./invitationScreen";
import { createInvitationFlow } from "./invitationFlow";
import type { Config } from "./api/contracts";
import { SignIn } from "./shell/SignIn";

const config: Config = { auth_mode: "development", supabase_url: "", supabase_publishable_key: "",
  ai_available: false, deployment_profile: "local", connection_console_url: null, release_id: null, qa: false };
function flow() {
  return createInvitationFlow({ kind: "valid", credentials: {
    access_token: "synthetic-access", refresh_token: "synthetic-refresh", type: "invite",
  } }, { auth: { validate: async () => "invited@example.test", updatePassword: async () => true,
    clear: async () => undefined } });
}
describe("password setup surface", () => {
  it("withholds password controls while checking", () => {
    const html = renderToStaticMarkup(<InvitationScreen flow={flow()} onSignIn={vi.fn()} />);
    expect(html).toContain('role="status"');
    expect(html).not.toContain('type="password"');
    expect(html).not.toContain("synthetic-access");
  });
  it("provides labelled new-password and confirmation controls after validation", async () => {
    const setup = flow();
    await setup.start();
    const html = renderToStaticMarkup(<InvitationScreen flow={setup} onSignIn={vi.fn()} />);
    expect(html.match(/autoComplete="new-password"/g)).toHaveLength(2);
    expect(html.match(/minLength="12" maxLength="128"/g)).toHaveLength(2);
    expect(html.match(/<label>/g)).toHaveLength(2);
    expect(html).toContain('aria-describedby="password-help"');
  });
  it("shows generic unavailable-link feedback without token or provider diagnostics", async () => {
    const setup = createInvitationFlow({ kind: "invalid" }, { auth: {
      validate: async () => null, updatePassword: async () => false, clear: async () => undefined,
    } });
    await setup.start();
    const html = renderToStaticMarkup(<InvitationScreen flow={setup} onSignIn={vi.fn()} />);
    expect(html).toContain('role="alert"');
    expect(html).not.toContain('type="password"');
    expect(html).not.toMatch(/synthetic-access|synthetic-refresh/);
  });
  it("returns to ordinary sign-in after successful setup without publishing a token", async () => {
    const setup = flow();
    const signIn = vi.fn();
    await setup.start();
    await setup.submit("synthetic-password", "synthetic-password");
    const html = renderToStaticMarkup(<InvitationScreen flow={setup} onSignIn={signIn} />);
    expect(html).toContain('role="status"');
    expect(html).not.toContain('type="password"');
    expect(signIn).not.toHaveBeenCalled();
  });
  it("preserves the local development login", () => {
    const html = renderToStaticMarkup(<SignIn config={config} onToken={vi.fn()} />);
    expect(html).toContain("Development token");
    expect(html).toContain('autoComplete="current-password"');
    expect(html).not.toContain('type="email"');
  });
});
