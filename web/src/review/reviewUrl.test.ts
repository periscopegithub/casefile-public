import {describe, expect, it} from "vitest";
import {routeTabs} from "../router/routes";
import {isQueueTab, reviewHref} from "./reviewUrl";

describe("the review URL", () => {
  it("builds review links with the tab and the open proposal", () => {
    // Given a tab, and an open proposal.
    // Then the link names the tab and the proposal, encoded.
    expect(reviewHref("awaiting")).toBe("/review?tab=awaiting");
    expect(reviewHref("all", "q1")).toBe("/review?tab=all&proposal=q1");
    expect(reviewHref("mine", "a b")).toBe("/review?tab=mine&proposal=a+b");
    // And only the three queue tabs are queue tabs.
    expect(routeTabs.review.filter(isQueueTab)).toEqual(["awaiting", "mine", "all"]);
  });
});
