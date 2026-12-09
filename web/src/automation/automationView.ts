import type { ViewSnapshot } from "../copilot/viewContextContract";

export function automationView(trigger: string): ViewSnapshot {
  return { view: "automation", title: "Automation", object_ids: [], focus_id: trigger || null };
}
