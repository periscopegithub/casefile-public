import type { ViewSnapshot } from "../copilot/viewContextContract";

export function hypothesesView(q: string): ViewSnapshot {
  return { view: "hypotheses", title: "Hypotheses", query: q, object_ids: [], focus_id: null };
}
