import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {api} from "../api/client";
import {assistantPluginsSchema, clearOldAssistantSwitches, loadAssistantPlugins, switchAssistantPlugin} from "./assistantPluginsApi";
import {SCOPE, pluginTree} from "./settingsFixtures";

const tree = {...pluginTree, controls: {scope: SCOPE, revision: 2, choices: [{id: "tool-query-objects", enabled: false}],
  queued: 1, running: 2}};
const NativeRequest = Request;
const reply = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {status, headers: {"Content-Type": "application/json"}});

function serve(answer: () => Response | Promise<Response>) {
  const requests: Request[] = [];
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    if (input instanceof NativeRequest) requests.push(input.clone());
    return answer();
  });
  vi.stubGlobal("fetch", fetcher);
  return {requests, fetcher};
}

beforeEach(() => vi.stubGlobal("Request", class extends NativeRequest {
  constructor(input: RequestInfo | URL, init?: RequestInit) {
    super(typeof input === "string" ? new URL(input, "http://127.0.0.1:8077") : input, init);
  }
}));
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks(); });

describe("administrator plugin switch contract", () => {
  it("retains disabled choices and validates revisions, counts and booleans", () => {
    // Given a plugin tree whose one choice is turned off.
    // Then parsing keeps the controls exactly.
    expect(assistantPluginsSchema.parse(tree).controls).toEqual(tree.controls);
    // When a revision or a count is negative, or a choice is not a boolean.
    for (const invalid of [{revision: -1}, {running: -1}, {queued: -1}, {scope: "not-a-scope"},
      {choices: [{id: "tool-query-objects", enabled: "false"}]}]) {
      // Then the tree is refused.
      expect(assistantPluginsSchema.safeParse({...tree, controls: {...tree.controls, ...invalid}}).success).toBe(false);
    }
    // When the dormant-switch flag is reported.
    // Then it is kept.
    expect(assistantPluginsSchema.parse({...tree, controls: {...tree.controls, saved_switches_out_of_scope: true}})
      .controls?.saved_switches_out_of_scope).toBe(true);
  });

  it("sends the exact confirmed scope/revision once, with no retry on a stale response", async () => {
    // Given the administrator's API client.
    let answer = () => reply(tree);
    const {requests, fetcher} = serve(() => answer());
    const change = {id: "tool-query-objects", enabled: true, expected_scope: SCOPE, expected_revision: 2};
    // When a confirmed switch is sent.
    expect(await switchAssistantPlugin(api("admin"), change, new AbortController().signal)).toEqual(tree);
    // Then one POST carries the bearer and exactly the confirmed change.
    const request = requests[0];
    if (!(request instanceof NativeRequest)) throw new Error("Missing request");
    expect(request.url).toBe("http://127.0.0.1:8077/api/personal-ai/plugins/switch");
    expect(request.method).toBe("POST");
    expect(request.headers.get("Authorization")).toBe("Bearer admin");
    expect(await request.json()).toEqual(change);
    // When the server answers that the configuration changed.
    answer = () => reply({detail: "Plugin configuration changed; refresh."}, 409);
    // Then the call fails once, with no retry.
    await expect(switchAssistantPlugin(api("admin"), change, new AbortController().signal)).rejects.toThrow();
    expect(fetcher).toHaveBeenCalledTimes(2);
    // When old switches are cleared for the shown scope and revision.
    answer = () => reply(tree);
    const revision = {expected_scope: SCOPE, expected_revision: 2};
    expect(await clearOldAssistantSwitches(api("admin"), revision, new AbortController().signal)).toEqual(tree);
    // Then one POST to clear-old carries exactly that revision.
    const cleared = requests[2];
    if (!(cleared instanceof NativeRequest)) throw new Error("Missing request");
    expect(cleared.url).toBe("http://127.0.0.1:8077/api/personal-ai/plugins/clear-old");
    expect(cleared.method).toBe("POST");
    expect(await cleared.json()).toEqual(revision);
    expect(fetcher).toHaveBeenCalledTimes(3);
  });

  it("hides the section for refused callers", async () => {
    // Given the owner route answering the tree.
    const {requests} = serve(() => reply(tree));
    // When the owner loads the plugins.
    // Then the tree is ready and came from one GET of the owner route.
    expect(await loadAssistantPlugins(api("owner-token"))).toEqual({kind: "ready", tree});
    expect(requests[0]?.url).toBe("http://127.0.0.1:8077/api/personal-ai/plugins");
    expect(requests[0]?.method).toBe("GET");
    // When the caller is refused.
    for (const code of [401, 403, 404]) {
      serve(() => reply({detail: "Organisation AI is limited to its administrators"}, code));
      // Then there is nothing to show.
      expect(await loadAssistantPlugins(api("viewer-token"))).toEqual({kind: "none"});
    }
    // When the answer does not match the contract.
    serve(() => reply({profile: 3}));
    // Then the error says to check the profile, with no retry.
    expect(await loadAssistantPlugins(api("owner-token"))).toEqual({kind: "error", retry: false,
      message: "The assistant plugin list could not be read. Reload the page; if it still fails, check the plugins in the deployment profile."});
    // When the server or the network fails.
    for (const code of [500, 503]) {
      serve(() => reply({detail: "unavailable"}, code));
      // Then the error offers a retry.
      expect(await loadAssistantPlugins(api("owner-token"))).toEqual({kind: "error", message: "The assistant plugin list could not be loaded.", retry: true});
    }
    serve(() => { throw new TypeError("Failed to fetch"); });
    expect(await loadAssistantPlugins(api("owner-token"))).toEqual({kind: "error", message: "The assistant plugin list could not be loaded.", retry: true});
  });
});
