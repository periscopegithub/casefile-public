import { captureInvitation, type InvitationLink } from "./invitation";
import type { InvitationFlow } from "./invitationFlow";

let captured: InvitationLink = typeof window === "undefined" ? { kind: "none" }
  : captureInvitation({ href: window.location.href,
    replace: url => window.history.replaceState(null, "", url) });
let flow: InvitationFlow | null = null;

export function invitationAtStartup(create: (link: InvitationLink) => InvitationFlow): InvitationFlow | null {
  if (flow) return flow;
  if (captured.kind === "none") return null;
  flow = create(captured);
  captured = { kind: "none" };
  return flow;
}

export function finishInvitation(): void {
  captured = { kind: "none" };
  flow = null;
}
