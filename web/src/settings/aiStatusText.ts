import { organisationState, pauseReason } from "../personalAI";
import type { PersonalStatus } from "../personalAI";
import { effortLabels } from "../personalReasoning";

export const privacyNotice = "Your question, earlier answers in this conversation, pinned results and the excerpts the assistant reads go to OpenAI through the organisation’s ChatGPT connection, with storage off. Your administrator sees how many requests you make, not what you ask.";

export function allowanceText(status: PersonalStatus): string {
  const used = status.allowance_used ?? 0;
  return status.allowance_limit === null || status.allowance_limit === undefined
    ? `${used} model request${used === 1 ? "" : "s"} used today (no daily limit)`
    : `${used} of ${status.allowance_limit} model requests used today · resets 00:00 UTC`;
}

export function pausedText(status: PersonalStatus): string {
  const at = status.paused_at
    ? ` at ${new Date(status.paused_at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}` : "";
  return `Paused: ${pauseReason(status.paused_reason ?? "")}${at}; your AI administrator must test it again.`;
}

export function memberMessage(status: PersonalStatus): string {
  switch (organisationState(status)) {
    case "Ready":
      return `Ready · ${status.provider ?? "ChatGPT"} · ${status.model ?? "model"} · ${effortLabels[status.effort]} effort · up to ${status.time_budget_seconds / 60} minutes per question`;
    case "Paused":
      return pausedText(status);
    case "Reconnect required":
      return "Reconnect required: your AI administrator must reconnect it.";
    case "Not set up":
      return "Not set up: your AI administrator connects it for everyone; evidence search works now.";
    case "Waiting for test":
      return "Waiting for your AI administrator to test it; evidence search works now.";
    default:
      return "Unavailable; evidence search works now.";
  }
}
