import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TurnControls, TurnElapsed, type TurnControlsProps } from "./TurnControls";
import { controlRun, rejectedCitation } from "./turnControlsFixtures";

afterEach(() => vi.useRealTimers());
describe("turn elapsed record", () => {
  it("shows elapsed from created_at against the run's pinned budget while active", () => {
    vi.useFakeTimers(); vi.setSystemTime(new Date("2026-10-11T00:01:05Z"));
    const html = renderToStaticMarkup(<TurnElapsed run={controlRun} />);
    expect(html).toContain("Elapsed: 1m 05s");
    expect(html).toContain("Time budget: 5m 00s");
  });
  it.each(["completed", "failed", "cancelled"] as const)("does not invent a terminal %s duration", status => {
    vi.useFakeTimers(); vi.setSystemTime(new Date("2026-10-11T00:01:05Z"));
    expect(renderToStaticMarkup(<TurnElapsed run={{ ...controlRun, status }} />)).toContain("Elapsed: Not recorded");
  });
  it("does not run a live clock on historical rows", () => {
    expect(renderToStaticMarkup(<TurnElapsed run={controlRun} historyOnly />)).toContain("Elapsed: Not recorded");
  });
  it.each(["", "not-a-date", "2026-10-11T00:02:00Z"])("does not invent elapsed time from invalid or future created_at: %s", created_at => {
    vi.useFakeTimers(); vi.setSystemTime(new Date("2026-10-11T00:01:05Z"));
    expect(renderToStaticMarkup(<TurnElapsed run={{ ...controlRun, created_at }} />)).toContain("Elapsed: Not recorded");
  });
  it("keeps a missing historical budget unknown instead of using a default", () => {
    expect(renderToStaticMarkup(<TurnElapsed run={{ ...controlRun, reasoning: null }} historyOnly />)).toContain("Time budget: Not recorded");
  });
});

const rerun = { blocked: false, onEdit: () => {}, onRerun: async () => {} };
const controls: TurnControlsProps = { run: { ...controlRun, status: "failed" }, editable: true, historyOnly: false,
  busy: false, aiReady: true, onCancel: async () => {}, rerun };
const buttons = (html: string) => [...html.matchAll(/<button\b([^>]*)>([\s\S]*?)<\/button>/g)].map(([, attributes = "", label = ""]) => ({
  label, disabled: attributes.includes('disabled=""'), describedBy: /aria-describedby="([^"]*)"/.exec(attributes)?.[1] ?? null,
  type: /type="button"/.test(attributes) }));
describe("turn control permission gates", () => {
  it.each([
    { name: "AI paused", props: { aiReady: false } },
    { name: "busy", props: { busy: true } },
  ])("disables Run again when $name", ({ props }) => {
    const html = renderToStaticMarkup(<TurnControls {...controls} {...props} />);
    expect(html).toMatch(/<button[^>]*disabled=""[^>]*>Run again<\/button>/);
  });
  it("leaves evidence search Edit question and Run again enabled while AI is unavailable", () => {
    const html = renderToStaticMarkup(<TurnControls {...controls} run={{ ...controls.run, mode: "evidence_search" }} aiReady={false} />);
    expect(html).toContain("Run again"); expect(html).toContain("Edit question"); expect(html).not.toContain("disabled=");
  });
  it.each(["queued", "running"] as const)("never offers Edit question or Run again for a %s run", status => {
    const html = renderToStaticMarkup(<TurnControls {...controls} run={{ ...controlRun, status }} />);
    expect(html).not.toContain("Run again"); expect(html).not.toContain("Edit question");
  });
  it.each(["running", "failed", "cancelled"] as const)("hides mutation controls on a historical %s row", status => {
    expect(renderToStaticMarkup(<TurnControls {...controls} run={{ ...controlRun, status }} historyOnly />)).not.toContain("<button");
  });
  it("omits Edit question and Run again when the parent did not supply them", () => {
    const { rerun: _rerun, ...withoutRerun } = controls;
    const html = renderToStaticMarkup(<TurnControls {...withoutRerun} />);
    expect(html).not.toContain("Run again"); expect(html).not.toContain("Edit question");
  });
  it.each([{ editable: false }, { busy: true }])("disables active cancellation with permissions %j", props => {
    const html = renderToStaticMarkup(<TurnControls {...controls} {...props} run={controlRun} />);
    expect(html).toMatch(/<button[^>]*disabled=""[^>]*>Cancel investigation<\/button>/);
  });
  it("does not gate cancellation on current AI readiness", () => {
    const html = renderToStaticMarkup(<TurnControls {...controls} run={controlRun} aiReady={false} />);
    expect(html).toContain("Cancel investigation"); expect(html).not.toContain("disabled=");
  });
  it("leaves the unchanged server error renderer to its parent", () => {
    expect(renderToStaticMarkup(<TurnControls {...controls} run={{ ...controls.run, error: rejectedCitation }} />)).not.toContain("Answer contains");
  });
});

describe("Edit question and Run again on finished turns", () => {
  it.each(["completed", "failed", "cancelled"] as const)("offers Edit question, then Run again, on a %s turn in place of Resend question", status => {
    const html = renderToStaticMarkup(<TurnControls {...controls} run={{ ...controlRun, status }} />);
    expect(buttons(html)).toEqual([
      { label: "Edit question", disabled: false, describedBy: null, type: true },
      { label: "Run again", disabled: false, describedBy: null, type: true },
    ]);
    expect(html).not.toContain("Resend question");
    expect(html).not.toContain("Cancel investigation");
  });
  it("hides both on a historical completed row", () => {
    expect(renderToStaticMarkup(<TurnControls {...controls} run={{ ...controlRun, status: "completed" }} historyOnly />)).not.toContain("<button");
  });
  it("disables both, described by the lines that say why, while no new turn can start", () => {
    const html = renderToStaticMarkup(<TurnControls {...controls} rerun={{ ...rerun, blocked: true, describedBy: "limit-line" }} />);
    expect(buttons(html)).toEqual([
      { label: "Edit question", disabled: true, describedBy: "limit-line", type: true },
      { label: "Run again", disabled: true, describedBy: "limit-line", type: true },
    ]);
  });
  it.each(["personal", "live"] as const)("disables both on a %s turn while Ask AI is not ready, described by its reason line", mode => {
    const html = renderToStaticMarkup(<TurnControls {...controls} run={{ ...controlRun, mode, status: "completed" }} aiReady={false}
      rerun={{ ...rerun, describedBy: "ai-reason" }} />);
    expect(buttons(html).map(({ label, disabled, describedBy }) => ({ label, disabled, describedBy }))).toEqual([
      { label: "Edit question", disabled: true, describedBy: "ai-reason" },
      { label: "Run again", disabled: true, describedBy: "ai-reason" },
    ]);
  });
  it("names no reason while both buttons are available", () => {
    const html = renderToStaticMarkup(<TurnControls {...controls} rerun={{ ...rerun, describedBy: "limit-line" }} />);
    expect(buttons(html).map(button => [button.disabled, button.describedBy])).toEqual([[false, null], [false, null]]);
  });
  it("keeps cancellation the only control while the turn runs, even when no new turn can start", () => {
    const html = renderToStaticMarkup(<TurnControls {...controls} run={controlRun} rerun={{ ...rerun, blocked: true, describedBy: "busy-line" }} />);
    expect(buttons(html)).toEqual([{ label: "Cancel investigation", disabled: false, describedBy: null, type: true }]);
  });
});
