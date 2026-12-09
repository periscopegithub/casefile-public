import type { JsonValue } from "./entityContracts";

const DATE = /^\d{4}-\d{2}-\d{2}$/;
const TIMESTAMP = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/;

export function isAbsent(value: JsonValue | undefined): value is null | undefined {
  return value === undefined || value === null;
}

// Dates are read as text, never through Date, so no time zone can move them to another day.
export function formatValue(value: JsonValue | undefined): string {
  if (isAbsent(value)) return "";
  if (typeof value === "string") {
    if (DATE.test(value)) return value;
    const stamp = TIMESTAMP.exec(value);
    return stamp ? `${stamp[1] ?? ""} ${stamp[2] ?? ""}` : value;
  }
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (Array.isArray(value)) return value.map(formatValue).filter(Boolean).join(", ");
  return JSON.stringify(value);
}
