import { useEffect, useState, useSyncExternalStore } from "react";
import type { ReactNode } from "react";
import { ArrowRight } from "lucide-react";
import type { InvitationFlow } from "./invitationFlow";
import { Button } from "./ui/button";

const card = "flex flex-col gap-4 rounded-xl bg-card p-6 text-sm text-card-foreground ring-1 ring-foreground/10 "
  + "[&_label]:flex [&_label]:flex-col [&_label]:gap-1.5 [&_label]:font-medium [&_[role=alert]]:text-destructive";
const input = "h-8 w-full min-w-0 rounded-lg border border-input bg-input/30 px-2.5 py-1 text-sm outline-none "
  + "focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-50";

function Heading({ children }: { readonly children: ReactNode }) {
  return <h2 className="font-heading text-xl font-semibold">{children}</h2>;
}

export function InvitationScreen({ flow, onSignIn }: {
  readonly flow: InvitationFlow; readonly onSignIn: (success: boolean) => void;
}) {
  const state = useSyncExternalStore(flow.subscribe, flow.getSnapshot, flow.getSnapshot);
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  useEffect(() => flow.attach(), [flow]);
  async function submit() {
    const saving = flow.submit(password, confirmation);
    setPassword("");
    setConfirmation("");
    await saving;
  }
  function signIn(success: boolean) {
    setPassword("");
    setConfirmation("");
    void flow.cancel().then(() => onSignIn(success));
  }
  switch (state.kind) {
    case "checking":
      return <section className={card}><Heading>Set up your password</Heading>
        <p role="status">Checking your invitation…</p>
        <Button type="button" variant="outline" onClick={() => signIn(false)}>Return to sign in</Button></section>;
    case "invalid":
      return <section className={card}><Heading>Link unavailable</Heading>
        <p role="alert">This link is invalid or expired. Ask the operator for a new invitation or recovery link.</p>
        <Button type="button" variant="outline" onClick={() => signIn(false)}>Return to sign in</Button></section>;
    case "complete":
      return <section className={card}><Heading>Password saved</Heading>
        <p role="status">Sign in with your email and new password to open your workspace.</p>
        <Button type="button" onClick={() => signIn(true)}>Continue to sign in<ArrowRight /></Button></section>;
    case "ready":
    case "saving":
      return <form className={card} onSubmit={event => { event.preventDefault(); void submit(); }}>
        <Heading>Set up your password</Heading>
        <p>{state.kind === "ready" ? `Choose a new password for ${state.email}.` : "Saving your new password…"}</p>
        <p id="password-help" className="text-muted-foreground">Use 12–128 characters.</p>
        <label>New password<input type="password" autoComplete="new-password" minLength={12} maxLength={128}
          aria-describedby="password-help" value={password} disabled={state.kind === "saving"}
          onChange={event => setPassword(event.target.value)} required className={input} /></label>
        <label>Confirm new password<input type="password" autoComplete="new-password" minLength={12} maxLength={128}
          value={confirmation} disabled={state.kind === "saving"}
          onChange={event => setConfirmation(event.target.value)} required className={input} /></label>
        {state.kind === "ready" && state.error && <p role="alert">{state.error}</p>}
        {state.kind === "saving" && <p role="status">Saving password…</p>}
        <Button type="submit" disabled={state.kind === "saving"}>
          {state.kind === "saving" ? "Saving…" : "Save password"}<ArrowRight /></Button>
        <Button type="button" variant="outline" disabled={state.kind === "saving"} onClick={() => signIn(false)}>Cancel setup</Button>
      </form>;
  }
}
