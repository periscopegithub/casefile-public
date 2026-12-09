import {describe, expect, it} from "vitest";
import {sourcesHref} from "./sourcesUrl";

describe("the sources URL", () => {
  it("builds sources links with the query and the page", () => {
    // Given no query, a query with a page, and the defaults spelled out.
    // Then the link holds only what differs from the defaults.
    expect(sourcesHref()).toBe("/sources");
    expect(sourcesHref({q: "a b", page: 2})).toBe("/sources?q=a+b&page=2");
    expect(sourcesHref({q: "", page: 1})).toBe("/sources");
  });
});
