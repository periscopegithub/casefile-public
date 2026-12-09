import { useSyncExternalStore } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { PersonalStatus } from "../personalAI";
import { AssistantPluginsView } from "./AssistantPlugins";
import { assistantPluginsSchema } from "./assistantPluginsApi";
import type { AssistantPlugins } from "./assistantPluginsApi";
import { AssistantPluginSwitches } from "./AssistantPluginSwitches";
import { OrganisationAI, UsageTable } from "./OrganisationAI";
import { models, pluginTree, status, withSession } from "./settingsFixtures";

const OLD_NAME = new RegExp("cas" + "efile", "i");

vi.mock("react", async importOriginal => {
  const actual = await importOriginal<typeof import("react")>();
  return { ...actual, useSyncExternalStore: vi.fn(actual.useSyncExternalStore) };
});
afterEach(() => { vi.clearAllMocks(); });

function render(value: PersonalStatus): string {
  vi.mocked(useSyncExternalStore).mockReturnValue({ status: value, busy: false, error: "", authorizeURL: null, notice: "",
    models, test: null, testError: "", testUncertain: false });
  return renderToStaticMarkup(withSession(<OrganisationAI token="admin" accountId="local-developer" />));
}

const tree: AssistantPlugins = {
  profile: "default", description: "Read-only analytical assistant", prompt_version: "personal-analyst-v13",
  modes: ["evidence_search", "personal"], tools: ["query_objects"], disabled: ["tool-analyze-path"],
  plugins: [
    { id: "policy-answer-validation", plugin: "harbor/policy-answer-validation", role: "policy", mandatory: true, version: "1",
      description: "Server-validated citations", services: ["answer_validator"], requires: ["prompt"] },
    { id: "local-note", plugin: "local:plugin", role: "observer", mandatory: false, version: "1",
      description: "<img src=x onerror=alert(1)><script>alert(2)</script>", services: [], requires: [] },
  ],
};

describe("Organisation AI administration", () => {
  it("shows the shared connection, everyone's allowance and the questions in progress", () => {
    // Given a ready shared connection with one question queued and one running.
    const html = render(status);
    // Then the screen says it serves everyone and shows the status, allowance, queue and controls.
    expect(html).toContain("One AI connection serves every user in this deployment. Changes here apply to everyone.");
    expect(html).toContain("Ready · ChatGPT (Sign in with ChatGPT) · test-model");
    expect(html).toContain("7 of 20 model requests used today · resets 00:00 UTC");
    expect(html).toContain("1 question queued · 1 running.");
    for (const control of [">Reconnect<", ">Test<", ">Disconnect<"]) expect(html).toContain(control);
    expect(html).toMatch(/<h2[^>]*>Organisation AI<\/h2>/);
    for (const section of ["Allowance today", "Usage by person", "Activity"]) {
      expect(html).toMatch(new RegExp(`<h3[^>]*>${section}</h3>`));
    }
  });
  it("describes a pause with its reason", () => {
    // Given a connection paused by the provider's rate limit.
    const html = render({ ...status, ready: false, paused_reason: "rate_limited", queued: 0, running: 0 });
    // Then the status line gives the reason.
    expect(html).toContain("Paused: provider rate limit reached");
  });
  it("offers a credential-free Mac console link instead of remote OAuth", () => {
    // Given a connection managed through the Mac console.
    const html = render({ ...status, connection_mode: "mac_console", asynchronous_tests: true,
      connection_console_url: "http://127.0.0.1:8020/" });
    // Then the console link shows and no OAuth control or link is offered.
    expect(html).toContain('href="http://127.0.0.1:8020/"');
    expect(html).toContain("Connect on this Mac");
    expect(html).toContain("Connect on this Mac (opens the local console)");
    expect(html).toContain("After reconnecting, test the connection before asking questions.");
    expect(html).not.toContain("A connection test is still required.");
    expect(html).not.toContain(">Reconnect<");
    expect(html).not.toContain("auth.openai.com");
  });
  it.each(["http://127.0.0.1:8020/?token=secret", "http://user:secret@127.0.0.1:8020/", "https://evil.test/"])
    ("withholds unsafe console links: %s", url => {
      // Given a console address with credentials, a query or another host.
      const html = render({ ...status, connection_mode: "mac_console", connection_console_url: url });
      // Then no link and no part of the secret is rendered.
      expect(html).not.toContain('href=');
      expect(html).not.toContain("secret");
      expect(html).toContain("Ask the operator for the local console address on the backend Mac.");
    });
  it("says Ontograph when opened away from the loopback address", () => {
    // Given the screen rendered away from http://127.0.0.1.
    const html = render(status);
    // Then it names Ontograph, never the old product name.
    expect(html).toContain("Open Ontograph at the API’s http://127.0.0.1 address on this Mac to manage Organisation AI.");
    expect(html).not.toMatch(OLD_NAME);
  });
  it("lists usage as counts per person", () => {
    // Given one person's usage today.
    const html = renderToStaticMarkup(<UsageTable caption="Today" rows={[{ user_id: "investigator-one",
      questions: { completed: 2, failed: 1 }, model_requests: 5, tokens: 900, tests: 0 }]} />);
    // Then the table counts their questions by outcome.
    expect(html).toContain("investigator-one");
    expect(html).toContain("2 completed, 1 failed");
    expect(html).toContain("<caption>Today</caption>");
    // When nobody used Organisation AI.
    // Then the table says so.
    expect(renderToStaticMarkup(<UsageTable caption="Today" rows={[]} />)).toContain("No Organisation AI use in this period.");
  });
});

describe("assistant plugin composition view", () => {
  it("lists every plugin with its role, marks mandatory policies and offers no controls", () => {
    // Given a profile with a mandatory policy and an optional observer.
    const html = renderToStaticMarkup(<AssistantPluginsView tree={tree} />);
    // Then every plugin is listed with its role and the policy is marked mandatory, with no control.
    expect(html).toContain("Assistant plugins · default profile");
    expect(html).toContain('aria-label="Assistant plugins"');
    expect(html).not.toContain("data-pin");
    expect(html).not.toContain("<details");
    expect(html).toContain('data-plugin="policy-answer-validation" data-mandatory="true"');
    expect(html).toContain("Mandatory · always on");
    expect(html).toContain("Policy"); expect(html).toContain("Observer");
    expect(html).toContain("Turned off in this profile: tool-analyze-path");
    expect(html).not.toMatch(/<(button|input|select)\b/);
  });
  it("renders plugin descriptions as text, never markup", () => {
    // Given a plugin description holding markup.
    const html = renderToStaticMarkup(<AssistantPluginsView tree={tree} />);
    // Then it is escaped text.
    expect(html).not.toContain("<img"); expect(html).not.toContain("<script");
    expect(html).toContain("&lt;img src=x onerror=alert(1)&gt;&lt;script&gt;");
  });
  it("puts the overview before the rows and keeps rows compact and readable", () => {
    // Given the profile overview and its rows.
    const html = renderToStaticMarkup(<AssistantPluginsView tree={tree} />);
    // Then the overview comes first, in order, and the rows use labels rather than raw ids.
    const order = ["Read-only analytical assistant", "Prompt version:", "Turned off in this profile", "The deployment profile sets this list",
      "Plugins in this profile (2)", 'data-plugin="policy-answer-validation"'].map(text => html.indexOf(text));
    expect(order.every(index => index >= 0)).toBe(true);
    expect(order).toEqual([...order].sort((a, b) => a - b));
    expect(html).toContain("Modes: Evidence search, Personal AI");
    expect(html).not.toContain("evidence_search");
    expect(html).toContain("1 graph tool<");
    expect(html).toContain('role="list"');
    expect(html).not.toContain("harbor/policy-answer-validation");
    expect(html.match(/>Plugin: local:plugin</g)).toHaveLength(1);
    expect(html.match(/>version 1</g)).toHaveLength(2);
    expect(html.match(/>Mandatory · always on</g)).toHaveLength(1);
  });
  it("handles sparse or unusual profile data without awkward text", () => {
    // Given a sparse profile whose name already ends in "profile", with an empty and a two-line description.
    const sparse: AssistantPlugins = { ...tree, profile: "Audit profile", description: "", modes: [], tools: ["a", "b"], disabled: [],
      plugins: [{ ...tree.plugins[0]!, description: "" }, { ...tree.plugins[1]!, description: "First line\nSecond line" }] };
    const html = renderToStaticMarkup(<AssistantPluginsView tree={sparse} />);
    // Then the title, modes and counts read naturally and nothing empty is rendered.
    expect(html).toContain("Assistant plugins · Audit profile<");
    expect(html).not.toContain("profile profile");
    expect(html).toContain("Modes: none");
    expect(html).toContain("2 graph tools");
    expect(html).not.toContain("Turned off in this profile");
    expect(html).not.toMatch(/<p[^>]*><\/p>/);
    expect(html).toContain("First line\nSecond line");
  });
  it("labels tool plugins as graph tools", () => {
    // Given the default profile's rows, one of them a tool.
    const html = renderToStaticMarkup(<AssistantPluginsView tree={assistantPluginsSchema.parse(pluginTree)} />);
    // Then the tool row is labelled Graph tool.
    expect(html).toMatch(/data-plugin="tool-query-objects"[\s\S]*>Graph tool</);
    expect(html).toContain("Context");
  });
  it("lists context-current-view and the mandatory policy-next-steps", () => {
    // Given the default profile with its switch choices.
    const plugins = assistantPluginsSchema.parse(pluginTree);
    // When the administrator's switches render inside the view.
    const html = renderToStaticMarkup(withSession(<AssistantPluginsView tree={plugins}>
      <AssistantPluginSwitches tree={plugins} onChange={() => undefined} />
    </AssistantPluginsView>));
    // Then policy-next-steps is listed as mandatory with no switch.
    expect(html).toContain('data-plugin="policy-next-steps" data-mandatory="true"');
    expect(html).not.toContain('aria-label="policy-next-steps"');
    // And tool-query-objects and context-current-view each have a switch that is on.
    const switches = html.match(/<button[^>]*role="switch"[^>]*>/g) ?? [];
    for (const id of ["tool-query-objects", "context-current-view"]) {
      const control = switches.find(tag => tag.includes(`aria-label="${id}"`));
      expect(control).toContain('aria-checked="true"');
    }
    expect(html.match(/role="switch"/g)).toHaveLength(2);
  });
  it.each([true, false])("discloses dormant saved switches only when reported (%s)", dormant => {
    // Given a tree that reports whether saved switches are out of scope.
    const scoped = assistantPluginsSchema.parse({
      profile: "default", description: "", prompt_version: "personal-analyst-v13",
      modes: [], tools: [], plugins: [], disabled: [],
      controls: { scope: "a".repeat(64), revision: 0, choices: [], queued: 0, running: 0,
        saved_switches_out_of_scope: dormant },
    });
    const html = renderToStaticMarkup(<AssistantPluginsView tree={scoped} />);
    // Then the notice shows exactly when it is reported.
    expect(html.includes("Saved switches no longer apply to this release")).toBe(dormant);
  });
});
