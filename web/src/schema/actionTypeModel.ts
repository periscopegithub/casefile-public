import type { JsonValue } from "../entities/entityContracts";
import type { ActionTypeEntry } from "../proposals/proposalContracts";

export const ACTION_STARTER: Readonly<Record<string, JsonValue>> = {
  id: "record_relationship",
  label: "Record relationship",
  description: "Link two objects, citing the source that records the relationship.",
  parameters: [
    { name: "source", label: "From", kind: "object", object_types: [] },
    { name: "target", label: "To", kind: "object", object_types: [] },
  ],
  edits: [{ op: "create_link", type: "LINK_TYPE_ID", source: "$source", target: "$target" }],
  review: "approver",
  evidence: { min_sources: 1, quote_required: true },
  entry: "graph_pair",
};

export function reviewText(review: "approver" | "automatic"): string {
  return `review: ${review}`;
}

export function editText(entry: ActionTypeEntry): string {
  return JSON.stringify({ ...(entry.draft ?? entry.definition), version: undefined }, null, 2);
}
