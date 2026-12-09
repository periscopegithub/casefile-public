import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { chatRunProps, chatTurn, failureSteps, withSession } from "./analyticalTestFixtures";
import { ChatRun, ErrorText } from "./ChatRun";
import type { ChatTurn } from "./chatContracts";
import type { NextSteps } from "./failureReasons";
import { runSchema, type Run } from "./runContracts";

describe("failed turn errors", () => {
  it("keeps a rejected citation together with its quotation marks", () => {
    const html = renderToStaticMarkup(<ErrorText message={'Answer contains a reference that was not retrieved: "[[summary:abc123]]"'} />);
    expect(html).toBe('Answer contains a reference that was not retrieved: <span class="error-token">&quot;[[summary:abc123]]&quot;</span>');
    expect(renderToStaticMarkup(<ErrorText message="Answer contains an unsupported inline reference: [[R9]] (not a retrieved reference)" />))
      .toContain('<span class="error-token">[[R9]]</span> (not a retrieved reference)');
    expect(renderToStaticMarkup(<ErrorText message="Analytical time limit reached" />)).toBe("Analytical time limit reached");
  });
  it("shows a failed turn's status and error as plain text, leaving announcements to the transcript announcer", () => {
    const run = runSchema.parse({ id: "r1", question: "Which runs moved?", mode: "personal", status: "failed", created_at: "now", result: null,
      steps: [], error: 'Answer contains a reference that was not retrieved: "[[summary:abc123]]"', model: "fixture", attempts: 1 });
    const html = renderToStaticMarkup(withSession(<ChatRun {...chatRunProps(chatTurn(run))} />));
    expect(html).toContain('<p class="chat-status">Failed</p>');
    expect(html).toContain('<p class="error">Answer contains a reference that was not retrieved: <span class="error-token">&quot;[[summary:abc123]]&quot;</span></p>');
    expect(html).not.toMatch(/role="(alert|status)"/);
  });
});

const rejected = "Inline reference is not attached to this claim: [[R3]] (retrieved but not cited by any claim)";
function coded(failure_code: string | null, run: Pick<Run, "status" | "error"> & Partial<Run>): ChatTurn {
  return chatTurn(runSchema.parse({ id: "r1", question: "Which runs moved?", mode: "personal", created_at: "now", result: null, steps: [],
    model: "fixture", attempts: 1, ...run }), { failure_code });
}
function render(turn: ChatTurn, nextSteps: NextSteps = failureSteps) {
  return renderToStaticMarkup(withSession(<ChatRun {...chatRunProps(turn)} nextSteps={nextSteps} />));
}
const text = (html: string) => html.replace(/<[^>]+>/g, " ").replaceAll("&#x27;", "'").replaceAll("&quot;", '"').replace(/\s+/g, " ").trim();
function notice(html: string) {
  const start = html.indexOf('<div class="error assistant-failure">');
  if (start < 0) return "";
  const tags = /<\/?div\b[^>]*>/g;
  tags.lastIndex = start;
  let depth = 0;
  for (let tag = tags.exec(html); tag; tag = tags.exec(html)) {
    depth += tag[0].startsWith("</") ? -1 : 1;
    if (depth === 0) return html.slice(start, tag.index + tag[0].length);
  }
  return html.slice(start);
}
const buttons = (html: string) => [...html.matchAll(/<button\b([^>]*)>([\s\S]*?)<\/button>/g)].map(([, attributes = "", label = ""]) =>
  ({ label: text(label), disabled: attributes.includes('disabled=""'), type: /type="button"/.test(attributes) }));

describe("coded failure notices", () => {
  it("names the reason for a coded failure and keeps the server sentence, with its citation token, as Details", () => {
    const html = render(coded("answer_rejected", { status: "failed", error: rejected }));
    expect(html).toContain('<p class="chat-status">Failed</p>');
    expect(text(notice(html))).toBe(`The answer failed Ontograph's citation checks, so it isn't shown. Try a narrower question. Details: ${rejected}`);
    expect(notice(html)).toContain('Details: Inline reference is not attached to this claim: <span class="error-token">[[R3]]</span> (retrieved but not cited by any claim)');
    expect(html).not.toContain("Investigation failed. Try sending your question again.");
    expect(html).not.toMatch(/role="(alert|status)"|aria-live/);
    expect(buttons(notice(html))).toEqual([]);
  });

  it.each([
    ["ai_unavailable", "Organisation AI worker is offline. Ask your operator to start it with --personal-ai.", ["Switch to Search evidence", "Open AI status"]],
    ["mode_unavailable", "This assistant profile does not include the requested mode", ["Switch to Search evidence"]],
    ["context_invalid", "Unknown selected object in conversation context", ["Change context"]],
    ["limit_reached", "Analytical tool-call limit reached", []],
  ] as const)("offers the %s next steps as enabled buttons that never send", (code, error, labels) => {
    const html = render(coded(code, { status: "failed", error }));
    expect(text(notice(html))).toContain(`Details: ${error}`);
    expect(buttons(notice(html))).toEqual(labels.map(label => ({ label, disabled: false, type: true })));
  });

  it("disables the next steps while the composer is locked", () => {
    const turn = coded("ai_unavailable", { status: "failed", error: "Organisation AI worker is offline. Ask your operator to start it with --personal-ai." });
    expect(text(notice(render(turn)))).toContain("Organisation AI isn't available right now.");
    expect(buttons(notice(render(turn, { ...failureSteps, locked: true }))).map(button => button.disabled)).toEqual([true, true]);
  });

  it("shows an administrator stop in place of the generic cancelled sentence, and leaves a user's own cancel unchanged", () => {
    const stopped = render(coded("admin_stopped", { status: "cancelled", error: "Stopped: the AI administrator changed the model. Ask again; no automatic retry." }));
    expect(stopped).toContain('<p class="chat-status">Cancelled</p>');
    expect(text(notice(stopped))).toBe("Your AI administrator changed Organisation AI while this ran. "
      + "Details: Stopped: the AI administrator changed the model. Ask again; no automatic retry.");
    expect(stopped).not.toContain("This investigation was cancelled");
    const paused = render(coded("ai_paused", { status: "cancelled", error: "Stopped: Organisation AI is paused (rate_limited). Ask again after the AI administrator tests it; no automatic retry." }));
    expect(text(notice(paused))).toContain("Organisation AI is paused until your AI administrator tests it.");
    expect(paused).not.toContain("This investigation was cancelled");
    const own = render(coded(null, { status: "cancelled", error: null }));
    expect(own).toContain('<p class="muted">This investigation was cancelled. You can send another question.</p>');
    expect(own).not.toContain("assistant-failure");
  });

  it("keeps today's line for a failed turn without a code, and for a code on a turn that did not fail", () => {
    const worker = render(coded(null, { status: "failed", error: "The worker stopped." }));
    expect(worker).toContain('<p class="error">The worker stopped.</p>');
    const silent = render(coded(null, { status: "failed", error: null }));
    expect(silent).toContain('<p class="error">Investigation failed. Try sending your question again.</p>');
    for (const html of [worker, silent]) expect(html).not.toContain("assistant-failure");
    expect(render(coded("unexpected", { status: "completed", error: null }))).not.toContain("assistant-failure");
  });

  it("shows an unknown code as unexpected, and leaves Details out when the server stored no sentence", () => {
    const later = render(coded("a_later_code", { status: "failed", error: "A sentence from a later server." }));
    expect(text(notice(later))).toBe("Something went wrong. Details: A sentence from a later server.");
    const timeout = render(coded("unexpected", { status: "failed", error: "" }));
    expect(text(notice(timeout))).toBe("Something went wrong.");
    expect(timeout).not.toContain("Details:");
    expect(timeout).not.toContain("Investigation failed. Try sending your question again.");
  });
});
