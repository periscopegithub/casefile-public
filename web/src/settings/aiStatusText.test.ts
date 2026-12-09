import {describe, expect, it} from "vitest";
import * as strings from "./aiStatusText";
import {allowanceText, memberMessage, pausedText, privacyNotice} from "./aiStatusText";
import {offStatus as off, readyStatus as ready} from "./settingsFixtures";

describe("Organisation AI allowance text", () => {
  it("counts a single request in the singular", () => {
    // Given a ready connection with no daily limit.
    // When one or two requests were used today.
    // Then the count reads in the singular, then the plural.
    expect(allowanceText({...ready, allowance_used: 1, allowance_limit: null})).toBe("1 model request used today (no daily limit)");
    expect(allowanceText({...ready, allowance_used: 2, allowance_limit: null})).toBe("2 model requests used today (no daily limit)");
  });
});

describe("protected Organisation AI wording", () => {
  it("keeps only the protected strings once the old status panel is gone", () => {
    // Given the settings status text module.
    // Then it exports the four protected strings and nothing else.
    expect(Object.keys(strings).sort()).toEqual(["allowanceText", "memberMessage", "pausedText", "privacyNotice"]);
  });
  it("keeps the privacy notice word for word", () => {
    // Given the privacy notice members read before asking.
    // Then it is word for word the approved text.
    expect(privacyNotice).toBe("Your question, earlier answers in this conversation, pinned results and the excerpts the assistant reads go to OpenAI through the organisation’s ChatGPT connection, with storage off. Your administrator sees how many requests you make, not what you ask.");
  });
  it("keeps the allowance text", () => {
    // Given statuses with and without a daily limit.
    // Then the allowance reads as before.
    expect(allowanceText(ready)).toBe("3 of 20 model requests used today · resets 00:00 UTC");
    expect(allowanceText({...ready, allowance_limit: null})).toBe("3 model requests used today (no daily limit)");
    expect(allowanceText({...ready, allowance_used: 1, allowance_limit: null})).toBe("1 model request used today (no daily limit)");
    expect(allowanceText(off)).toBe("0 model requests used today (no daily limit)");
  });
  it("keeps the read-only status text members see", () => {
    // Given each connection state a member can see.
    // Then each reads as the approved sentence.
    expect(memberMessage(ready)).toBe("Ready · ChatGPT (Sign in with ChatGPT) · test-model · High effort · up to 5 minutes per question");
    expect(memberMessage({...off, enabled: true, connected: true, ready: true})).toBe("Ready · ChatGPT · model · Model default effort · up to 2 minutes per question");
    expect(memberMessage({...ready, ready: false, paused_reason: "subscription_sharing_usage_limit_exceeded"}))
      .toBe("Paused: provider usage limit reached; your AI administrator must test it again.");
    const pausedAt = 1_760_000_000, time = new Date(pausedAt * 1000).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
    expect(pausedText({...ready, paused_reason: "rate_limited", paused_at: pausedAt}))
      .toBe(`Paused: provider rate limit reached at ${time}; your AI administrator must test it again.`);
    expect(memberMessage({...ready, error: "reconnect_required"})).toBe("Reconnect required: your AI administrator must reconnect it.");
    expect(memberMessage({...ready, connected: false, ready: false})).toBe("Not set up: your AI administrator connects it for everyone; evidence search works now.");
    expect(memberMessage({...ready, ready: false})).toBe("Waiting for your AI administrator to test it; evidence search works now.");
    expect(memberMessage(off)).toBe("Unavailable; evidence search works now.");
  });
});
