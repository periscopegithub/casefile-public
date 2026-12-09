import {describe, expect, it} from "vitest";
import {eventText, statusLine} from "./organisationAIText";
import {adminEvent, emptyDetail, readyStatus, status} from "./settingsFixtures";

const event = (action: string, detail: Parameters<typeof adminEvent>[1] = {}) => eventText(adminEvent(action, detail));

describe("Organisation AI administrator text", () => {
  it("describes each administrator action in plain words", () => {
    // Given administrator events of each kind.
    // Then each reads as a plain sentence.
    expect(event("model.changed", {previous_model: "a", model: "b"})).toBe("changed the model from a to b");
    expect(event("turns.stopped", {count: 2, reason: "effort"})).toBe("stopped 2 questions (thinking effort change)");
    expect(event("turns.stopped", {count: 1, reason: "rate_limited"})).toBe("stopped 1 question (provider rate limit reached)");
    expect(event("test.passed", {tokens: 12})).toBe("tested the connection (12 tokens)");
    expect(event("paused", {reason: "subscription_sharing_usage_limit_exceeded", triggered_by: "investigator-one"}))
      .toBe("paused Organisation AI (provider usage limit reached) during a question from investigator-one");
  });

  it("describes switches and their stop reason in administrator activity", () => {
    // Given a plugin switch event for tool-query-objects.
    const detail = {...emptyDetail, plugin_id: "tool-query-objects", enabled: true};
    const switched = {...adminEvent("plugins.changed"), detail};
    // Then turning it on, off and the stopped questions read as plain sentences.
    expect(eventText(switched)).toBe("turned on assistant plugin tool-query-objects");
    expect(eventText({...switched, detail: {...detail, enabled: false}})).toBe("turned off assistant plugin tool-query-objects");
    expect(eventText({...switched, action: "turns.stopped", detail: {...detail, reason: "plugins", count: 3}}))
      .toBe("stopped 3 questions (assistant plugin change)");
  });

  it("names the shared connection in its status line", () => {
    // Given a ready shared connection with its provider and model.
    // Then the status line names the state, the provider and the model.
    expect(statusLine(status)).toBe("Ready · ChatGPT (Sign in with ChatGPT) · test-model");
    // When the provider is not reported.
    const {provider: _provider, ...unnamed} = readyStatus;
    // Then ChatGPT is named.
    expect(statusLine(unnamed)).toBe("Ready · ChatGPT · test-model");
    // When the connection is paused.
    // Then the line gives the pause and its reason.
    expect(statusLine({...status, ready: false, paused_reason: "rate_limited"}))
      .toBe("Paused: provider rate limit reached; your AI administrator must test it again.");
  });
});
