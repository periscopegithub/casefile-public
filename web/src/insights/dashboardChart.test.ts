import {describe, expect, it} from "vitest";
import {boundedRatios, chartGroups, currencyProperty, decimalSign, fullGroupLabel} from "./dashboardChart";
import {summaryGroup, summaryVersion} from "./summaryFixtures";

describe("the insights dashboard chart values", () => {
  it("scales huge decimals without overflow or loss of labels", () => {
    // Given a 700-digit value, its negative, zero, no value and a tiny value.
    const huge = "9".repeat(700);
    // When their bar ratios are computed.
    const ratios = boundedRatios([huge, `-${huge}`, "0", null, "0.001"]);
    // Then the ratios are finite and bounded by the absolute magnitude.
    expect(ratios).toEqual([1, 1, 0, 0, 0]);
    expect(ratios.every(Number.isFinite)).toBe(true);
    expect(boundedRatios(["0.00002", "0.00001"])).toEqual([1, 0.5]);
    expect(boundedRatios(["20", "100"])).toEqual([0.2, 1]);
  });

  it("distinguishes negatives, zero, and no numeric values", () => {
    // Given negative, negative zero, zero, missing and positive values.
    // Then each has its own sign.
    expect(["-1", "-0.00", "0", null, "1"].map(decimalSign)).toEqual(["negative", "zero", "zero", "empty", "positive"]);
  });

  it("filters monetary groups to one selected currency", () => {
    // Given a USD and a EUR group of a monetary sum.
    const eur = {...summaryGroup, keys: [{property: "currency", kind: "string" as const, value: "EUR"}]};
    // Then a monetary bar shows only its currency, never a mix, while counts show every group.
    expect(chartGroups([summaryGroup, eur], {measure: "Balance", currency: "USD"}, summaryVersion)).toEqual([summaryGroup]);
    expect(chartGroups([summaryGroup, eur], {measure: "Balance", currency: null}, summaryVersion)).toEqual([]);
    expect(chartGroups([summaryGroup, eur], {measure: "Rows", currency: null}, summaryVersion)).toHaveLength(2);
  });

  it("keeps full typed grouping labels including false, missing and empty strings", () => {
    // Given keys that are missing, false and an empty string.
    // Then the label names each property, value and kind.
    expect(fullGroupLabel({...summaryGroup, keys: [
      {property: "x", kind: "missing", value: null}, {property: "y", kind: "boolean", value: false},
      {property: "z", kind: "string", value: ""},
    ]})).toBe('x: Not recorded (missing) (missing) · y: false (boolean) · z: "" (string)');
    expect(fullGroupLabel({...summaryGroup, keys: []})).toBe("All input rows (no grouping)");
  });

  it("requires a currency for generic sums grouped by currency but never for counts", () => {
    // Given a generic sum and a count.
    const measure = {op: "sum", name: "Total", property: "units", currency_property: null} as const;
    // Then the sum needs the currency only when grouped by it, and the count never does.
    expect(currencyProperty(measure, ["currency"])).toBe("currency");
    expect(currencyProperty(measure, ["region"])).toBeNull();
    expect(currencyProperty({op: "count", name: "Rows"}, ["currency"])).toBeNull();
    const definition = {...summaryVersion, measures: [measure]};
    expect(chartGroups([summaryGroup], {measure: "Total", currency: null}, definition)).toEqual([]);
    expect(chartGroups([summaryGroup], {measure: "Total", currency: "USD"}, definition)).toEqual([summaryGroup]);
  });
});
