import {describe, expect, it} from "vitest";
import {filenameFrom} from "./download";

describe("the download helper", () => {
  it("takes the file name from Content-Disposition or falls back", () => {
    // Given the headers a download may carry.
    // Then a quoted or bare file name is used, without any path.
    expect(filenameFrom('attachment; filename="JD-TEXT-t1.txt"', "fallback.txt")).toBe("JD-TEXT-t1.txt");
    expect(filenameFrom("attachment; filename=a.csv", "fallback.txt")).toBe("a.csv");
    expect(filenameFrom('attachment; filename="../x.txt"', "fallback.txt")).toBe("x.txt");
    // And without a file name the fallback is used.
    expect(filenameFrom(null, "fallback.txt")).toBe("fallback.txt");
    expect(filenameFrom("inline", "fallback.txt")).toBe("fallback.txt");
  });
});
