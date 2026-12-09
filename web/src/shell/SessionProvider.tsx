import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { HTTPError } from "ky";
import { ACCOUNT_NOT_SET_UP, NO_TEAM, api, errorMessage, onIdentityRefusal } from "../api/client";
import type { IdentityRefusal } from "../api/client";
import { configSchema, sessionSchema } from "../api/contracts";
import type { Config, Session } from "../api/contracts";
import { Deployment } from "../api/deployment";
import { SessionContext } from "../api/session";
import type { SignedIn } from "../api/session";
import { clearConnectionTests } from "../connectionTestStorage";
import { releaseMatches } from "../release";
import { Button } from "../ui/button";
import { DeploymentBanner } from "./DeploymentBanner";
import { FullPageNotice } from "./FullPageNotice";
import { SignIn } from "./SignIn";

function Page({ config, children }: { readonly config: Config | null; readonly children: ReactNode }) {
  return (
    <div className="flex h-screen flex-col bg-background text-foreground">
      {config && <DeploymentBanner config={config} />}
      {children}
    </div>
  );
}

async function refusalOf(error: unknown): Promise<IdentityRefusal | null> {
  if (!(error instanceof HTTPError) || error.response.status !== 403) return null;
  try {
    const body: unknown = await error.response.clone().json();
    const detail = typeof body === "object" && body !== null && "detail" in body ? body.detail : null;
    return detail === ACCOUNT_NOT_SET_UP || detail === NO_TEAM ? detail : null;
  } catch {
    return null;
  }
}

// Kept outside the component so a desktop-guard flip, which unmounts this provider, keeps the
// sign-in; it lives in memory only, so a reload still asks for sign-in (D-2).
let signedInToken = "";

export function SessionProvider({ children }: { readonly children: ReactNode }) {
  const [config, setConfig] = useState<Config | null>(null);
  const [configError, setConfigError] = useState("");
  const [configAttempt, setConfigAttempt] = useState(0);
  const [token, setTokenState] = useState(() => signedInToken);
  const [session, setSession] = useState<Session | null>(null);
  const [refusal, setRefusal] = useState<IdentityRefusal | null>(null);
  const [signInError, setSignInError] = useState("");
  const [reads, setReads] = useState(0);
  const tokenRef = useRef(signedInToken);
  const setToken = useCallback((next: string) => {
    signedInToken = next;
    setTokenState(next);
  }, []);
  const reading = useRef(false);
  const refusalRef = useRef<IdentityRefusal | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    api("").get("config", { signal: controller.signal }).json()
      .then(raw => {
        if (!controller.signal.aborted) setConfig(configSchema.parse(raw));
      })
      .catch(async (error: unknown) => {
        if (controller.signal.aborted) return;
        const message = await errorMessage(error);
        if (!controller.signal.aborted) setConfigError(message);
      });
    return () => controller.abort();
  }, [configAttempt]);

  const current = config !== null && releaseMatches(config);
  useEffect(() => {
    if (!token || !current) return;
    const controller = new AbortController();
    reading.current = true;
    api(token).get("session", { signal: controller.signal }).json()
      .then(raw => {
        if (controller.signal.aborted) return;
        const identity = sessionSchema.parse(raw);
        clearConnectionTests(identity.user.staff_id);
        setSession(identity);
      })
      .catch(async (error: unknown) => {
        if (controller.signal.aborted) return;
        const refused = await refusalOf(error);
        if (controller.signal.aborted) return;
        if (refused === ACCOUNT_NOT_SET_UP) {
          refusalRef.current = refused;
          setRefusal(refused);
          return;
        }
        const message = await errorMessage(error);
        if (controller.signal.aborted) return;
        tokenRef.current = "";
        setToken("");
        setSession(null);
        setSignInError(message);
      })
      .finally(() => {
        if (!controller.signal.aborted) reading.current = false;
      });
    return () => {
      controller.abort();
      reading.current = false;
    };
  }, [token, current, reads, setToken]);

  const refresh = useCallback(() => setReads(count => count + 1), []);

  useEffect(() => onIdentityRefusal((_sentence, refusedToken) => {
    if (!refusedToken || refusedToken !== tokenRef.current) return;
    if (reading.current || refusalRef.current !== null) return;
    refresh();
  }), [refresh]);

  const signInWith = useCallback((next: string) => {
    tokenRef.current = next;
    refusalRef.current = null;
    setSignInError("");
    setRefusal(null);
    setSession(null);
    setToken(next);
  }, [setToken]);

  const signOut = useCallback(() => {
    clearConnectionTests();
    tokenRef.current = "";
    refusalRef.current = null;
    setToken("");
    setSession(null);
    setRefusal(null);
    setSignInError("");
  }, [setToken]);

  const signedIn = useMemo<SignedIn | null>(
    () => config && token && session ? { config, token, session, signOut, refresh } : null,
    [config, token, session, signOut, refresh],
  );

  if (!config)
    return (
      <Page config={null}>
        {configError ? (
          <FullPageNotice title="Ontograph" actions={
            <Button onClick={() => {
              setConfigError("");
              setConfigAttempt(count => count + 1);
            }}>Retry</Button>}>
            <p role="alert">{configError}</p>
          </FullPageNotice>
        ) : <main className="flex flex-1 items-center justify-center"><p role="status">Loading…</p></main>}
      </Page>
    );
  if (!current)
    return (
      <Page config={config}>
        <FullPageNotice title="Maintenance · version mismatch" actions={
          <Button onClick={() => window.location.reload()}>Reload page</Button>}>
          <p role="alert">This page and the server belong to different releases. Changes and AI are unavailable.</p>
          <p>Reload to get the current page. If this persists, ask the operator to finish the release.</p>
        </FullPageNotice>
      </Page>
    );
  const notice = refusal ?? (session && session.team === null && !session.user.is_admin ? NO_TEAM : null);
  return (
    <Deployment.Provider value={config}>
      {!token ? (
        <Page config={config}><SignIn config={config} onToken={signInWith} error={signInError || undefined} /></Page>
      ) : notice ? (
        <Page config={config}>
          <FullPageNotice title="Ontograph" actions={<Button variant="outline" onClick={signOut}>Sign out</Button>}>
            <p role="alert">{notice}</p>
          </FullPageNotice>
        </Page>
      ) : signedIn ? (
        <SessionContext.Provider value={signedIn}>{children}</SessionContext.Provider>
      ) : (
        <Page config={config}>
          <main className="flex flex-1 items-center justify-center"><p role="status">Checking access…</p></main>
        </Page>
      )}
    </Deployment.Provider>
  );
}
