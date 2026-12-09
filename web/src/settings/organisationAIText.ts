import { organisationState, pauseReason } from "../personalAI";
import type { AdminEvent, PersonalStatus } from "../personalAI";
import type { Effort } from "../personalReasoning";
import { pausedText } from "./aiStatusText";

export type Change = { readonly kind: "model"; readonly model: string }
  | { readonly kind: "effort"; readonly effort: Effort }
  | { readonly kind: "test" | "disconnect" | "connect" };

export const changeLabels: Readonly<Record<Change["kind"], string>> = {
  model: "Changing the model", effort: "Changing the thinking effort", test: "Testing the connection",
  disconnect: "Disconnecting", connect: "Reconnecting",
};

export const stopCauses: Readonly<Record<string, string>> = {
  model: "model change", effort: "thinking effort change", test: "connection test", disconnect: "disconnect",
  reconnect: "reconnect", plugins: "assistant plugin change",
};

export function count(value: number, unit: string): string { return `${value} ${unit}${value === 1 ? "" : "s"}`; }

export function eventText(event: AdminEvent): string {
  const { detail } = event;
  const reason = detail.reason ? pauseReason(detail.reason) : "";
  switch (event.action) {
    case "connect.started": return "started connecting ChatGPT";
    case "connect.completed": return "connected ChatGPT";
    case "connect.failed": return `could not connect ChatGPT (${reason || "unknown reason"})`;
    case "model.changed": return `changed the model from ${detail.previous_model ?? "none"} to ${detail.model ?? "none"}`;
    case "effort.changed":
      return `changed thinking effort from ${detail.previous_effort ?? "default"} to ${detail.effort ?? "default"}`;
    case "plugins.changed":
      return `turned ${detail.enabled ? "on" : "off"} assistant plugin ${detail.plugin_id ?? "not recorded"}`;
    case "test.passed": return `tested the connection${detail.tokens === null ? "" : ` (${count(detail.tokens, "token")})`}`;
    case "test.failed": return `connection test failed (${reason || "unknown reason"})`;
    case "disconnect": return "disconnected ChatGPT";
    case "turns.stopped":
      return `stopped ${count(detail.count ?? 0, "question")} (${stopCauses[detail.reason ?? ""] ?? (reason || "change")})`;
    case "paused":
      return `paused Organisation AI (${reason || "provider error"})${detail.triggered_by ? ` during a question from ${detail.triggered_by}` : ""}`;
    default: return event.action;
  }
}

export function statusLine(status: PersonalStatus): string {
  const state = organisationState(status);
  if (state === "Paused") return pausedText(status);
  return `${state} · ${status.provider ?? "ChatGPT"}${status.model ? ` · ${status.model}` : ""}`;
}
