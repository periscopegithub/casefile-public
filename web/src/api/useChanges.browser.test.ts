import {expect as browserExpect, type Request} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, openPage, sourcePath} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";

const NO_TEAM = "Ask a system admin to assign you to a Team.";
const entry = (actor: string) => ({at: "2026-11-24T09:00:00Z", actor, cause: {kind: "proposal", id: "p1"}, topics: ["records"]});
const sse = (...events: readonly [string, unknown][]): Reply => ({contentType: "text/event-stream",
  body: events.map(([event, data]) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`).join(": heartbeat\n\n")});
const hold = () => new Promise<Reply>(() => {});
const head = {entries: [], cursor: "e:0000000000000001", more: false};

let code: Bundle;
beforeAll(async () => {
  code = await bundle(`
    import {useEffect, useState} from "react";
    import {createRoot} from "react-dom/client";
    import {onIdentityRefusal} from "${sourcePath("api/client.ts")}";
    import {Deployment} from "${sourcePath("api/deployment.ts")}";
    import {SessionContext} from "${sourcePath("api/session.ts")}";
    import {ChangesProvider, useChangeFeed, useChanges} from "${sourcePath("api/useChanges.ts")}";
    function Feed() {
      const [changes, setChanges] = useState([]), [restarts, setRestarts] = useState(0), [refusals, setRefusals] = useState([]);
      useEffect(() => onIdentityRefusal((sentence, token) => setRefusals(items => [...items, token + ":" + sentence])), []);
      const live = useChangeFeed("t", true, entry => setChanges(items => [...items, entry.actor]), () => setRestarts(n => n + 1));
      return <>
        <output id="mode">{live.mode}</output><output id="error">{live.error}</output>
        <output id="changes">{changes.join(",")}</output><output id="restarts">{String(restarts)}</output>
        <output id="refusals">{refusals.join("|")}</output>
      </>;
    }
    const config = {auth_mode: "development", supabase_url: "", supabase_publishable_key: "", ai_available: false,
      deployment_profile: "local", connection_console_url: null, release_id: null, qa: false};
    const signedIn = {config, token: "t", signOut: () => {}, refresh: () => {}, session: {
      user: {staff_id: "cara", display_name: "Cara", is_admin: false},
      team: {id: "T0001", label: "Head office Global Global (T0001)", function: "global_approver"}, ai_admin: false}};
    function Subscriber({name}) {
      const [changes, setChanges] = useState([]);
      const live = useChanges({onChange: entry => setChanges(items => [...items, entry.actor])});
      return <output id={name}>{live.mode + "|" + changes.join(",")}</output>;
    }
    const app = location.search === "?provider"
      ? <Deployment.Provider value={config}><SessionContext.Provider value={signedIn}><ChangesProvider>
          <Subscriber name="first" /><Subscriber name="second" /><Subscriber name="third" />
        </ChangesProvider></SessionContext.Provider></Deployment.Provider>
      : <Feed />;
    createRoot(document.getElementById("root")).render(app);`);
}, 60000);

type Log = {heads: number; streams: string[]; polls: {after: string; at: number}[]; requests: Request[]};
async function open(stream: (index: number, request: Request) => Reply | Promise<Reply>, poll: (after: string) => Reply = after =>
  ({json: {entries: [], cursor: after, more: false}}), path = "/") {
  const log: Log = {heads: 0, streams: [], polls: [], requests: []};
  const opened = await openPage(code, (pathname, request) => {
    const url = new URL(request.url()), after = url.searchParams.get("after");
    if (pathname === "/api/changes") {
      if (after === null) { log.heads += 1; return {json: head}; }
      log.polls.push({after, at: Date.now()}); return poll(after);
    }
    if (pathname === "/api/changes/stream") {
      log.streams.push(after ?? ""); log.requests.push(request);
      return stream(log.streams.length - 1, request);
    }
    return undefined;
  }, {path});
  return {...opened, log};
}

describe("useChanges", () => {
  it("delivers one change once and reopens immediately with the latest cursor on reconnect", async () => {
    // Given a stream that sends one change, a new cursor and a reconnect, then stays open.
    const {browser, page, errors, log} = await open(index => index === 0
      ? sse(["change", entry("reviewer-a")], ["cursor", {cursor: "e:0000000000000002"}], ["reconnect", {}]) : hold());
    try {
      // Then the change arrives once, the stream reopens from the new cursor with the bearer, and nothing polls.
      await browserExpect(page.locator("#changes")).toHaveText("reviewer-a");
      await browserExpect.poll(() => log.streams).toEqual(["e:0000000000000001", "e:0000000000000002"]);
      await browserExpect(page.locator("#mode")).toHaveText("live");
      expect(log.requests[0]?.headers()["authorization"]).toBe("Bearer t");
      await page.waitForTimeout(1500);
      await browserExpect(page.locator("#changes")).toHaveText("reviewer-a");
      expect(log.heads).toBe(1);
      expect(log.polls).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("falls back to polling the feed no faster than every 5 s when the stream keeps failing", async () => {
    // Given a stream that always fails and a feed with one new change.
    const {browser, page, errors, log} = await open(() => "abort", after => ({json: after === head.cursor
      ? {entries: [entry("investigator-b")], cursor: "e:0000000000000003", more: false} : {entries: [], cursor: after, more: false}}));
    try {
      // Then it polls from the head cursor, at least 4.5 s apart, after two stream attempts.
      await browserExpect(page.locator("#mode")).toHaveText("polling", {timeout: 6000});
      await browserExpect.poll(() => log.polls.length, {timeout: 15000}).toBeGreaterThanOrEqual(3);
      expect(log.streams.length).toBe(2);
      expect(log.polls.map(poll => poll.after)).toEqual([head.cursor, "e:0000000000000003", "e:0000000000000003"]);
      const [first, second, third] = log.polls.map(poll => poll.at);
      expect((second ?? 0) - (first ?? 0)).toBeGreaterThanOrEqual(4500);
      expect((third ?? 0) - (second ?? 0)).toBeGreaterThanOrEqual(4500);
      await browserExpect(page.locator("#changes")).toHaveText("investigator-b");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("restarts from the head when the feed answers 410", async () => {
    // Given a stream that answers 410 once.
    const {browser, page, errors, log} = await open(index => index === 0
      ? {status: 410, json: {detail: "The change feed restarted; reload"}} : hold());
    try {
      // Then the feed restarts from a new head and reopens the stream.
      await browserExpect(page.locator("#restarts")).toHaveText("2");
      await browserExpect.poll(() => log.heads).toBe(2);
      await browserExpect.poll(() => log.streams.length).toBe(2);
      await browserExpect(page.locator("#changes")).toHaveText("");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("restarts when the stream reports a restarted feed", async () => {
    // Given a stream that reports a restarted feed.
    const {browser, page, errors, log} = await open(index => index === 0 ? sse(["restarted", {}]) : hold());
    try {
      // Then the feed restarts from a new head.
      await browserExpect(page.locator("#restarts")).toHaveText("2");
      await browserExpect.poll(() => log.heads).toBe(2);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("stops without retrying after a 401", async () => {
    // Given a stream that answers 401.
    const {browser, page, errors, log} = await open(() => ({status: 401, json: {detail: "Sign in again"}}));
    try {
      // Then live updates stop with the server's sentence and nothing retries or polls.
      await browserExpect(page.locator("#mode")).toHaveText("paused");
      await browserExpect(page.locator("#error")).toHaveText("Sign in again");
      await page.waitForTimeout(2500);
      expect(log.streams.length).toBe(1);
      expect(log.polls).toEqual([]);
      await browserExpect(page.locator("#refusals")).toHaveText("");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("pauses while the page is hidden and resumes from the stored cursor", async () => {
    // Given a stream that moves the cursor and reconnects, then stays open.
    const {browser, page, errors, log} = await open(index => index === 0
      ? sse(["cursor", {cursor: "e:0000000000000005"}], ["reconnect", {}]) : hold());
    try {
      await browserExpect.poll(() => log.streams.length).toBe(2);
      // When the page is hidden.
      await page.evaluate(() => {
        const state = {hidden: true};
        Object.defineProperty(document, "hidden", {configurable: true, get: () => state.hidden});
        Object.assign(window, {pageState: state});
        document.dispatchEvent(new Event("visibilitychange"));
      });
      // Then live updates pause.
      await browserExpect(page.locator("#mode")).toHaveText("paused");
      // When it is shown again.
      await page.evaluate(() => {
        (window as unknown as {pageState: {hidden: boolean}}).pageState.hidden = false;
        document.dispatchEvent(new Event("visibilitychange"));
      });
      // Then the stream resumes from the stored cursor without reading the head again.
      await browserExpect.poll(() => log.streams).toEqual(["e:0000000000000001", "e:0000000000000005", "e:0000000000000005"]);
      expect(log.heads).toBe(1);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("fans one connection out to every useChanges subscriber", async () => {
    // Given three subscribers under one provider, and a stream that sends one change and reconnects.
    const {browser, page, errors, log} = await open(index => index === 0
      ? sse(["change", entry("reviewer-a")], ["cursor", {cursor: "e:0000000000000002"}], ["reconnect", {}]) : hold(),
    undefined, "/?provider");
    try {
      // Then every subscriber sees the change once, over a single head read and one stream at a time.
      for (const name of ["first", "second", "third"]) {
        await browserExpect(page.locator(`#${name}`)).toHaveText("live|reviewer-a");
      }
      await browserExpect.poll(() => log.streams).toEqual(["e:0000000000000001", "e:0000000000000002"]);
      await page.waitForTimeout(1000);
      expect(log.heads).toBe(1);
      expect(log.streams).toHaveLength(2);
      expect(log.requests[0]?.headers()["authorization"]).toBe("Bearer t");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("reports a D6 sentence from the stream as an identity refusal", async () => {
    // Given a stream refused because the user no longer has a Team.
    const {browser, page, errors, log} = await open(() => ({status: 403, json: {detail: NO_TEAM}}));
    try {
      // Then live updates stop with that sentence, which is also reported with the token.
      await browserExpect(page.locator("#mode")).toHaveText("paused");
      await browserExpect(page.locator("#error")).toHaveText(NO_TEAM);
      await browserExpect(page.locator("#refusals")).toHaveText(`t:${NO_TEAM}`);
      await page.waitForTimeout(1500);
      expect(log.streams).toHaveLength(1);
      expect(log.polls).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});
