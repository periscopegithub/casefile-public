import type { SummaryGroup, SummaryMeasure, SummaryVersion } from "./summaryContracts";
import { summaryKeyLabel } from "./summaryHelpers";

export function currencyProperty(measure: SummaryMeasure, groupBy: readonly string[] = []): string | null {
  switch (measure.op) {
    case "count": return null;
    case "sum": {
      const property = measure.property.toLowerCase();
      return measure.currency_property ?? (["balance", "amount"].includes(property) || property.endsWith("_minor") || groupBy.includes("currency") ? "currency" : null);
    }
  }
}
export function chartCurrencies(groups: readonly SummaryGroup[], property: string): string[] {
  return [...new Set(groups.flatMap(group => group.keys.flatMap(key => key.property === property && key.kind === "string" ? [key.value] : [])))].sort();
}
export function chartGroups(groups: readonly SummaryGroup[], selection: { readonly measure: string; readonly currency: string | null }, definition: SummaryVersion) {
  const measure = definition.measures.find(item => item.name === selection.measure);
  if (!measure) return [];
  const property = currencyProperty(measure, definition.group_by);
  if (!property) return selection.currency === null ? groups : [];
  return groups.filter(group => group.keys.some(key => key.property === property && key.kind === "string" && key.value === selection.currency));
}
export function fullGroupLabel(group: SummaryGroup): string {
  return group.keys.length ? group.keys.map(key => `${key.property}: ${summaryKeyLabel(key)} (${key.kind})`).join(" · ") : "All input rows (no grouping)";
}
function magnitude(value: string) {
  const unsigned = value.replace(/^-/, "");
  const [integer = "", fraction = ""] = unsigned.split(".");
  const digits = `${integer}${fraction}`.replace(/^0+/, "");
  return { digits, exponent: digits.length - fraction.length };
}
export function boundedRatios(values: readonly (string | null)[]): number[] {
  const magnitudes = values.map(value => value === null ? { digits: "", exponent: 0 } : magnitude(value));
  const max = magnitudes.reduce((best, value) => {
    if (!value.digits) return best;
    if (!best.digits || value.exponent > best.exponent) return value;
    if (value.exponent < best.exponent) return best;
    const length = Math.max(value.digits.length, best.digits.length);
    return value.digits.padEnd(length, "0") > best.digits.padEnd(length, "0") ? value : best;
  }, { digits: "", exponent: 0 });
  if (!max.digits) return values.map(() => 0);
  const leading = (digits: string) => Number(`${digits[0]}.${digits.slice(1, 16)}`);
  return magnitudes.map(value => !value.digits ? 0 : Math.min(1, Math.max(0,
    leading(value.digits) / leading(max.digits) * 10 ** (value.exponent - max.exponent))));
}
export function decimalSign(value: string | null): "negative" | "positive" | "zero" | "empty" {
  if (value === null) return "empty";
  if (!magnitude(value).digits) return "zero";
  return value.startsWith("-") ? "negative" : "positive";
}
