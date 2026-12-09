import { passwordProblem, type InvitationCredentials, type InvitationLink } from "./invitation";
export interface InvitationAuth {
  validate(credentials: InvitationCredentials): Promise<string | null>;
  updatePassword(password: string): Promise<boolean>;
  clear(): Promise<void>;
}
export type InvitationState =
  | { readonly kind: "checking" | "saving" | "invalid" | "complete" }
  | { readonly kind: "ready"; readonly email: string; readonly error: string };
export function createInvitationFlow(link: InvitationLink, policy: {
  readonly auth: InvitationAuth;
}) {
  let pending: InvitationLink | null = link;
  let state: InvitationState = { kind: "checking" };
  let starting: Promise<void> | null = null;
  let cancelled = false;
  let mounts = 0;
  const listeners = new Set<() => void>();
  const publish = (next: InvitationState) => {
    state = next;
    for (const listener of listeners) listener();
  };
  const clear = () => policy.auth.clear().then(() => undefined, () => undefined);
  const cancel = async () => {
    cancelled = true;
    pending = null;
    publish({ kind: "invalid" });
    await clear();
  };
  const start = (): Promise<void> => {
    if (starting) return starting;
    const captured = pending;
    pending = null;
    if (cancelled || captured?.kind !== "valid") {
      publish({ kind: "invalid" });
      return Promise.resolve();
    }
    starting = policy.auth.validate(captured.credentials).then(async email => {
      if (cancelled || !email) {
        await clear();
        publish({ kind: "invalid" });
        return;
      }
      publish({ kind: "ready", email, error: "" });
    }, async () => {
      await clear();
      publish({ kind: "invalid" });
    });
    return starting;
  };
  const submit = async (password: string, confirmation: string): Promise<void> => {
    if (cancelled || state.kind !== "ready") return;
    const email = state.email;
    const problem = passwordProblem(password, confirmation);
    if (problem) {
      publish({ kind: "ready", email, error: problem });
      return;
    }
    publish({ kind: "saving" });
    const success = await policy.auth.updatePassword(password).then(value => value, () => false);
    if (cancelled) {
      await clear();
      return;
    }
    if (!success) {
      publish({ kind: "ready", email, error: "Could not save the password. Try again or request a new link." });
      return;
    }
    await clear();
    if (!cancelled) publish({ kind: "complete" });
  };
  return {
    getSnapshot: () => state,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    attach: () => {
      mounts += 1;
      void start();
      return () => {
        mounts -= 1;
        queueMicrotask(() => { if (mounts === 0) void cancel(); });
      };
    },
    start, submit, cancel,
  };
}
export type InvitationFlow = ReturnType<typeof createInvitationFlow>;
