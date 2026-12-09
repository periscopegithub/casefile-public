import {describe, expect, it} from "vitest";
import {COMPARE_LIMIT, parseCompareIds, validCompare} from "./compareIds";

const ids = (n: number) => Array.from({length: n}, (_, index) => `p${String(index + 1).padStart(2, "0")}`);

describe("compare ids", () => {
  it("splits, trims and drops empty ids", () => {
    // Given raw ids values.
    // When they are parsed.
    // Then the parts are trimmed and empty parts dropped.
    expect(parseCompareIds("a, b,,c")).toEqual(["a", "b", "c"]);
    expect(parseCompareIds("")).toEqual([]);
    expect(parseCompareIds(null)).toEqual([]);
  });

  it("accepts 2 to 10 distinct ids only", () => {
    // Given id lists of several sizes.
    // Then only 2 to 10 distinct ids are valid.
    expect(validCompare(ids(1))).toBe(false);
    expect(validCompare(ids(2))).toBe(true);
    expect(validCompare(ids(10))).toBe(true);
    expect(validCompare(ids(11))).toBe(false);
    expect(validCompare(["a", "a"])).toBe(false);
    expect(COMPARE_LIMIT).toBe("Compare 2 to 10 entities.");
  });
});
