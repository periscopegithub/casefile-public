import {describe, expect, it} from "vitest";
import {formatValue, isAbsent} from "./entityFormat";

describe("entity value format", () => {
  it("formats dates and timestamps without time-zone shifts", () => {
    // Given a date and a timestamp with an offset that would cross midnight in UTC.
    // When they are formatted.
    // Then the date stays as is and the timestamp keeps its own date and minute.
    expect(formatValue("1980-04-12")).toBe("1980-04-12");
    expect(formatValue("2024-03-01T23:30:00-05:00")).toBe("2024-03-01 23:30");
    expect(formatValue("2024-03-01T00:15:00Z")).toBe("2024-03-01 00:15");
    expect(formatValue("Tan Wei Ming")).toBe("Tan Wei Ming");
  });

  it("formats numbers, booleans, lists and objects", () => {
    // Given values of every JSON kind.
    // When they are formatted.
    // Then each reads as text, empty list items are dropped and absent values are empty.
    expect(formatValue(42)).toBe("42");
    expect(formatValue(true)).toBe("true");
    expect(formatValue(["a", null, 3])).toBe("a, 3");
    expect(formatValue({a: 1})).toBe('{"a":1}');
    expect(formatValue(null)).toBe("");
    expect(formatValue(undefined)).toBe("");
    expect(isAbsent(null)).toBe(true);
    expect(isAbsent(undefined)).toBe(true);
    expect(isAbsent("")).toBe(false);
    expect(isAbsent(0)).toBe(false);
  });
});
