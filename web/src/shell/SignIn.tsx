import { useState } from "react";
import { createClient } from "@supabase/supabase-js";
import type { Config } from "../api/contracts";
import { errorMessage } from "../api/client";
import { finishInvitation, invitationAtStartup } from "../invitationBootstrap";
import { createInvitationFlow } from "../invitationFlow";
import { createInvitationAuth } from "../invitationAuth";
import { InvitationScreen } from "../invitationScreen";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { Mark } from "./FullPageNotice";

export function SignIn({ config, onToken, error: passedError }: {
  readonly config: Config;
  readonly onToken: (token: string) => void;
  readonly error?: string | undefined;
}) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [setup, setSetup] = useState(() => invitationAtStartup(link => createInvitationFlow(link, {
    auth: createInvitationAuth(config),
  })));
  const [notice, setNotice] = useState("");
  const development = config.auth_mode === "development";
  async function signIn() {
    setBusy(true);
    setError("");
    try {
      if (development) {
        onToken(password);
        return;
      }
      if (!config.supabase_url || !config.supabase_publishable_key) {
        setError("Supabase is not configured. See the local setup instructions.");
        return;
      }
      const client = createClient(
        config.supabase_url,
        config.supabase_publishable_key,
        { auth: { persistSession: false, autoRefreshToken: false, detectSessionInUrl: false } },
      );
      const result = await client.auth.signInWithPassword({ email, password });
      if (result.error) throw result.error;
      if (result.data.session) onToken(result.data.session.access_token);
    } catch (caught: unknown) {
      setError(await errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="flex min-h-0 flex-1 items-center justify-center bg-background p-8 text-foreground">
      <div className="flex w-full max-w-sm flex-col gap-6">
        <div className="flex items-center gap-2 text-primary">
          <Mark className="size-7" />
          <span className="text-sm font-semibold tracking-[0.2em] text-muted-foreground uppercase">Ontograph</span>
        </div>
        {setup ? <InvitationScreen flow={setup} onSignIn={success => {
          finishInvitation();
          setSetup(null);
          setNotice(success ? "Password saved. Sign in with your new password." : "");
        }} /> : (
          <form
            className="flex flex-col gap-4 rounded-xl bg-card p-6 text-sm text-card-foreground ring-1 ring-foreground/10"
            onSubmit={event => {
              event.preventDefault();
              void signIn();
            }}
          >
            <h1 className="font-heading text-xl font-semibold">Sign in to Ontograph</h1>
            {notice && <p role="status" className="text-foreground">{notice}</p>}
            <p className="text-muted-foreground">
              {development
                ? "Local development access. Remote connections are blocked."
                : "Sign in with your invited account."}
            </p>
            {!development && (
              <label className="flex flex-col gap-1.5 font-medium">
                Email
                <Input
                  type="email"
                  autoComplete="username"
                  value={email}
                  onChange={event => setEmail(event.target.value)}
                  required
                />
              </label>
            )}
            <label className="flex flex-col gap-1.5 font-medium">
              {development ? "Development token" : "Password"}
              <Input
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={event => setPassword(event.target.value)}
                required
              />
            </label>
            {passedError && <p role="alert" className="text-destructive">{passedError}</p>}
            {error && <p role="alert" className="text-destructive">{error}</p>}
            <Button type="submit" size="lg" disabled={busy}>
              {busy ? "Checking access…" : "Sign in"}
            </Button>
            <small className="text-xs text-muted-foreground">
              Access follows your Team. A shared link does not grant access.
            </small>
          </form>
        )}
      </div>
    </main>
  );
}
