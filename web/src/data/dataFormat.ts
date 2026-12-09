import type { JsonValue } from "../entities/entityContracts";
import type { DatasetRevision } from "./datasetContracts";

export const REVISION_STATUS: Readonly<Record<DatasetRevision["status"], string>> = {
  queued: "Queued", running: "Validating", ready: "Ready for review", blocked: "Blocked by validation",
  approved: "Approved", rejected: "Rejected", cancelled: "Cancelled", failed: "Preview failed",
};

export function valueText(value: JsonValue | undefined): string {
  if (value === undefined) return "Missing";
  if (value === null) return "null";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return JSON.stringify(value, null, 2);
}

export function whenText(iso: string | null | undefined): string {
  if (!iso) return "";
  const time = new Date(iso);
  return Number.isNaN(time.getTime()) ? iso : time.toLocaleString();
}
