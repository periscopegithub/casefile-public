import {describe, expect, it} from "vitest";
import {graphHookEnabled} from "./graphHook";

describe("the graph test hook switch", () => {
  it("enables the hook in test mode", () => {
    // Given the test build, then the hook is on whatever the URL and the server say.
    expect(graphHookEnabled("test", "", {qa: false})).toBe(true);
    expect(graphHookEnabled("test", "?qa=0", {qa: false})).toBe(true);
  });

  it("enables it with ?qa=1 only when the server reports qa", () => {
    // Given a production build, then only ?qa=1 together with the server's qa switches it on.
    const rows: readonly (readonly [string, boolean, boolean])[] = [
      ["?qa=1", true, true],
      ["?seed=tan&qa=1", true, true],
      ["?qa=1", false, false],
      ["?qa=0", true, false],
      ["?qa=true", true, false],
      ["?seed=tan", true, false],
      ["", true, false],
      ["", false, false],
    ];
    for (const [search, qa, enabled] of rows) {
      expect(graphHookEnabled("production", search, {qa}), `${search} with qa ${String(qa)}`).toBe(enabled);
    }
    expect(graphHookEnabled("development", "?qa=1", {qa: false})).toBe(false);
  });
});
