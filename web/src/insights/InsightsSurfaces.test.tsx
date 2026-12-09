import {isValidElement} from "react";
import type {ReactElement, ReactNode} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import {afterEach, describe, expect, it, vi} from "vitest";
import {qualityReportFixture} from "../data/dataFixtures";
import {pipelineVersionSchema} from "../data/pipelineContracts";
import {DashboardEditor} from "./DashboardEditor";
import {DashboardPanelView} from "./DashboardPanelView";
import {DashboardResultTable} from "./DashboardResultTable";
import {DashboardSummary} from "./DashboardSummary";
import type {ResolvedPanel} from "./dashboardContracts";
import {barPanel, dashboardVersion, graphPanel, graphState, panelWith, resolvedGraph, resolvedSummary,
  tablePanel} from "./dashboardFixtures";
import {SummaryDefinitionEditor} from "./SummaryDefinitionEditor";
import {SummaryPreviewForm} from "./SummaryPreviewForm";
import {SummaryQualityReport} from "./SummaryQualityReport";
import {SummaryComparisonTable, SummaryResults} from "./SummaryResults";
import {SummaryReviewControls, SummaryRunView} from "./SummaryRunView";
import {SummarySourceDetails} from "./SummarySources";
import {buttons, buttonsNamed, eligible, ineligible, readyRun, summaryGroup, summaryInput, summaryRun, summarySource,
  summaryVersion, textOf, withSession} from "./summaryFixtures";
import type {Eligibility} from "../data/useApproval";

const recorded = vi.hoisted(() => ({writes: [] as unknown[]}));
vi.mock("react", async importOriginal => {
  const actual = await importOriginal<typeof import("react")>();
  return {...actual, useState: <T,>(initial: T | (() => T)) => {
    const [value, update] = actual.useState(initial);
    return [value, (next: import("react").SetStateAction<T>) => { recorded.writes.push(next); update(next); }] as const;
  }};
});
afterEach(() => { recorded.writes.length = 0; vi.clearAllMocks(); });

const SELF = "You proposed this change";
const ACKNOWLEDGE = "I inspected this exact result, input, source lineage and historical quality report.";
const BINDS = "Publication binds this definition version, input revision, source snapshot, historical quality report, "
  + "engine, result and lineage hashes to the expected workspace version. It creates an analytical result only; it adds "
  + "no graph entities or source assertions.";
const STALE = "The workspace version changed. Prepare a new preview before publication.";
const SAVING = "Saving creates version 2 from the panels shown here. Earlier versions remain unchanged.";

const render = (node: ReactNode) => renderToStaticMarkup(withSession(node));
const occurrences = (text: string, part: string) => text.split(part).length - 1;
const disabled = (attrs: string | undefined) => attrs?.includes('disabled=""') ?? false;
const only = (html: string, label: string) => {
  const found = buttonsNamed(html, label);
  if (found.length !== 1) throw new TypeError(`Expected one ${label} button, found ${found.length}`);
  return found[0]?.attrs ?? "";
};

type ControlProps = {readonly run?: typeof readyRun; readonly currentVersion?: number; readonly eligibility?: Eligibility;
  readonly locked?: boolean; readonly acknowledged?: boolean};
function controls(props: ControlProps = {}): string {
  return render(<SummaryReviewControls run={props.run ?? readyRun} currentVersion={props.currentVersion ?? 7}
    eligibility={props.eligibility ?? eligible} locked={props.locked ?? false} acknowledged={props.acknowledged ?? false}
    onAcknowledge={vi.fn()} onReview={vi.fn()} />);
}

const resolvedAll = (panels: readonly {readonly id: string}[]): ReadonlyMap<string, ResolvedPanel> =>
  new Map(panels.map(panel => [panel.id, {...resolvedSummary, panel_id: panel.id}]));

function find(node: unknown, prop: string, value: string): ReactElement<Record<string, unknown>> | undefined {
  if (Array.isArray(node)) {
    for (const child of node) { const match = find(child, prop, value); if (match) return match; }
    return undefined;
  }
  if (!isValidElement<Record<string, unknown>>(node)) return undefined;
  if (node.props[prop] === value) return node;
  return find(node.props.children, prop, value);
}

function elementText(node: unknown): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(elementText).join("");
  return isValidElement<{readonly children?: unknown}>(node) ? elementText(node.props.children) : "";
}

function control(node: unknown, matches: (element: ReactElement<Record<string, unknown>>) => boolean): () => void {
  const search = (item: unknown): ReactElement<Record<string, unknown>> | undefined => {
    if (Array.isArray(item)) {
      for (const child of item) { const match = search(child); if (match) return match; }
      return undefined;
    }
    if (!isValidElement<Record<string, unknown>>(item)) return undefined;
    if (typeof item.props.onClick === "function" && matches(item)) return item;
    return search(item.props.children);
  };
  const found = search(node);
  if (!found) throw new TypeError("Expected a matching control");
  return found.props.onClick as () => void;
}

describe("the insights summary surfaces", () => {
  it("shows exact review bindings and the expected workspace version", () => {
    // Given a ready run prepared against workspace version 7, read at version 8.
    // When its run view renders before eligibility is known.
    const html = render(<SummaryRunView run={readyRun} runs={[readyRun]} revisions={[summaryInput]} currentVersion={8}
      summaryId="balances" onUpdated={vi.fn()} onPrepare={vi.fn()} />);
    const text = textOf(html);
    // Then every binding is shown exactly, with the expected and the current workspace version.
    expect(text).toContain("Definition v2 · ready");
    expect(text).toContain("Revision 1 · input-1");
    expect(text).toContain("Expected workspace version");
    expect(text).toContain("7 · current 8");
    for (const [label, digest] of [["Definition SHA-256", "b"], ["Manifest SHA-256", "e"], ["Source lineage SHA-256", "f"],
      ["Result SHA-256", "1"], ["Group lineage SHA-256", "2"]] as const) {
      expect(text).toContain(label);
      expect(text).toContain(digest.repeat(64));
    }
    // And the decision waits for the eligibility check.
    expect(text).toContain("Checking who can approve…");
    expect(buttonsNamed(html, "Publish summary result")).toEqual([]);
    // And a published run names its reviewer and the applied workspace version.
    const published = textOf(render(<SummaryRunView run={summaryRun} runs={[summaryRun]} revisions={[summaryInput]}
      currentVersion={8} summaryId="balances" onUpdated={vi.fn()} onPrepare={vi.fn()} />));
    expect(published).toContain("Reviewed by ben");
    expect(published).toContain("applied workspace version 8");
    expect(published).toContain("9007199254740993.001");
  });

  it("shows an ineligible approver one inert Publish button with the server's reason", () => {
    // Given ana, who prepared the ready run.
    // When the review controls render with the server's refusal.
    const html = controls({eligibility: ineligible(SELF)});
    // Then one inert Publish button is offered, with no Reject, no acknowledgement and no enabled control.
    expect(only(html, "Publish summary result")).toContain('aria-disabled="true"');
    expect(buttonsNamed(html, "Reject summary result")).toEqual([]);
    expect(html).not.toContain('type="checkbox"');
    expect(textOf(html)).not.toContain(ACKNOWLEDGE);
    // And a blocked run offers one inert Reject button instead.
    const blocked = controls({run: {...readyRun, status: "blocked"}, eligibility: ineligible(SELF)});
    expect(only(blocked, "Reject summary result")).toContain('aria-disabled="true"');
    expect(buttonsNamed(blocked, "Publish summary result")).toEqual([]);
    expect(blocked).not.toContain('type="checkbox"');
  });

  it("offers acknowledgement, Publish and Reject to an eligible approver and blocks a stale preview", () => {
    // Given ben, who may approve, before he acknowledges the run.
    const fresh = controls();
    // Then the binding sentence and the acknowledgement show, and both decisions wait for it.
    expect(textOf(fresh)).toContain(BINDS);
    expect(textOf(fresh)).toContain(ACKNOWLEDGE);
    expect(fresh).toContain('type="checkbox"');
    expect(disabled(only(fresh, "Publish summary result"))).toBe(true);
    expect(disabled(only(fresh, "Reject summary result"))).toBe(true);
    // When he has acknowledged it at the expected workspace version.
    const ready = controls({acknowledged: true});
    // Then Publish and Reject are enabled.
    expect(disabled(only(ready, "Publish summary result"))).toBe(false);
    expect(only(ready, "Publish summary result")).not.toContain("aria-disabled");
    expect(disabled(only(ready, "Reject summary result"))).toBe(false);
    // When the workspace version has moved on.
    const stale = controls({acknowledged: true, currentVersion: 8});
    // Then the stale sentence is an alert and neither decision is possible.
    expect(stale).toMatch(new RegExp(`role="alert"[^>]*>${STALE}<`));
    expect(disabled(only(stale, "Publish summary result"))).toBe(true);
    expect(disabled(only(stale, "Reject summary result"))).toBe(true);
    // And while another request is open both decisions are locked.
    const locked = controls({acknowledged: true, locked: true});
    expect(disabled(only(locked, "Publish summary result"))).toBe(true);
    expect(disabled(only(locked, "Reject summary result"))).toBe(true);
    // And a run that is neither ready nor blocked has no decision controls.
    expect(textOf(controls({run: summaryRun, acknowledged: true}))).not.toContain("Publish summary result");
  });

  it("says when no historical quality report was evaluated", () => {
    // Given a run without a retained quality report.
    const absentHtml = render(<SummaryQualityReport run={readyRun} />);
    const absent = textOf(absentHtml);
    // Then its absence is not shown as a pass.
    expect(absent).toContain("Historical source quality · not evaluated");
    expect(absent).toContain("No historical quality report. This does not mean quality checks passed.");
    expect(absentHtml).not.toMatch(/passed<\/summary>/);
    // And a retained report shows each check with its status and the acknowledged warning.
    const kept = textOf(render(<SummaryQualityReport run={{...readyRun, input_quality_report: qualityReportFixture,
      input_acknowledged_warning_ids: ["warn-1"]}} />));
    expect(kept).toContain("Historical source quality · policy v2");
    expect(kept).toContain("Names present · blocking · passed");
    expect(kept).toContain("Known country · warning · not evaluable");
    expect(kept).toContain("Warning acknowledged when this source revision was approved.");
  });

  it("renders result headers once, with no per-cell headings", () => {
    // Given a ready run with one group.
    // When its results render.
    const html = render(<SummaryResults run={readyRun} runs={[readyRun]} />);
    const text = textOf(html);
    // Then each column header appears once, as a header, with no per-cell heading.
    for (const header of ["Typed group", "Measures", "Source rows"]) {
      expect(occurrences(text, header)).toBe(1);
      expect(html).toMatch(new RegExp(`<th\\b[^>]*>${header}</th>`));
    }
    expect(html).not.toContain("summary-cell-heading");
    // And the exact values, the exclusions and the contribution controls show.
    expect(text).toContain("9007199254740993.001");
    expect(text).toContain("Missing excluded: 1 · null excluded: 1");
    expect(buttonsNamed(html, "Inspect all 3 group rows")).toHaveLength(1);
    expect(buttonsNamed(html, "Inspect Balance contributions (1)")).toHaveLength(1);
    expect(text).toContain("Calculated summary");
    expect(text).toContain("not original evidence or a verified investigative finding");
    expect(text).toContain("not cumulative object history or current display choices");
  });

  it("renders exact escaped quotes and both raw and source mappings for joined rows", () => {
    // Given a joined source row whose excerpt holds markup and whose fields pass through a recipe.
    const pipeline = pipelineVersionSchema.parse({pipeline_id: "normalize", version: 2, engine_version: "2",
      created_by: "ana", created_at: "2026-09-26", request_id: summaryVersion.request_id,
      steps: [{op: "trim", field: "amount_raw", output: "balance_clean"}]});
    const row = {...summarySource, pipeline,
      source: {...summarySource.source, quote: '<script>alert("x")</script>,9007199254740993.001'},
      reference_source: {...summarySource.source, dataset_id: "banks", upload_id: "bank-upload"},
      reference_values: {name: "Harbour Bank"}, reference_property_fields: {name: "bank_name"}, reference_pipeline: pipeline};
    // When its details render.
    const html = render(<SummarySourceDetails row={row} busy={false} onDownload={vi.fn()} />);
    const text = textOf(html);
    // Then the excerpt is escaped, never live markup.
    expect(html).toContain("&lt;script&gt;");
    expect(html).not.toContain("<script>");
    expect(text).toContain('<script>alert("x")</script>,9007199254740993.001');
    // And the raw fields, the recipe and the joined reference source with its own mapping show.
    for (const part of ["amount_raw", "balance_clean", "normalize · v2", "bank-upload", "bank_name", "Harbour Bank",
      "Joined reference source"]) expect(text).toContain(part);
    // And each source offers its download as a button, never a link.
    expect(buttonsNamed(html, "Download original upload · accounts · row 1")).toHaveLength(1);
    expect(buttonsNamed(html, "Download original upload · banks · row 1")).toHaveLength(1);
    expect(html).not.toContain("href=");
  });

  it("requires an explicit approved revision choice and keeps a prepared run's revision pinned", () => {
    // Given an approved revision 2, the approved revision 1 and an unapproved ready revision.
    const newer = {...summaryInput, id: "input-2", number: 2};
    const unapproved = {...summaryInput, id: "unapproved", number: 3, status: "ready" as const};
    const props = {path: "summaries/balances", version: summaryVersion, revisions: [newer, summaryInput, unapproved],
      currentVersion: 5, onQueued: vi.fn()};
    // When a new preview form renders.
    const blank = render(<SummaryPreviewForm {...props} prepared={null} />);
    // Then no revision is chosen and the preview cannot be queued.
    expect(blank).toMatch(/<option value="" selected="">Select an approved revision explicitly/);
    expect(disabled(only(blank, "Queue summary preview"))).toBe(true);
    expect(textOf(blank)).not.toContain("Newer approved revision");
    // When a rerun is prepared from a run on revision 1.
    const prepared = render(<SummaryPreviewForm {...props} prepared={summaryRun} />);
    // Then revision 1 stays chosen, only approved revisions are offered, and the newer one is pointed out.
    expect(prepared).toMatch(/<option value="input-1" selected="">/);
    expect(prepared).toContain('value="input-2"');
    expect(prepared).not.toContain('value="unapproved"');
    expect(textOf(prepared)).toContain("Newer approved revision 2 is available. This preview retains revision 1");
    expect(disabled(only(prepared, "Queue summary preview"))).toBe(false);
  });

  it("renders added, changed and absent historical groups with exact values", () => {
    // Given an earlier result with USD and GBP groups, and a later one with a changed USD and a new EUR group.
    const keyed = (value: string) => ({...summaryGroup, keys: [{property: "currency", kind: "string" as const, value}]});
    const changed = {...summaryGroup, measures: summaryGroup.measures.map(measure => measure.op === "sum"
      ? {...measure, value: "12.50"} : measure)};
    // When the comparison renders.
    const html = render(<SummaryComparisonTable before={[summaryGroup, keyed("GBP")]} after={[changed, keyed("EUR")]} />);
    const text = textOf(html);
    // Then each group carries its change, and an absent group is not shown as deleted evidence.
    const rows = [...html.matchAll(/<tr\b[^>]*>([\s\S]*?)<\/tr>/g)].slice(1).map(match => textOf(match[1] ?? ""));
    expect(rows).toHaveLength(3);
    expect(rows.find(row => row.includes('"USD"'))).toContain("changed");
    expect(rows.find(row => row.includes('"EUR"'))).toContain("added");
    expect(rows.find(row => row.includes('"GBP"'))).toContain("absent");
    expect(rows.find(row => row.includes('"EUR"'))).toContain("Group absent");
    expect(rows.find(row => row.includes('"GBP"'))).toContain("Group absent");
    expect(text).toContain("Absent means absent from this input, not deletion of evidence.");
    // And both the earlier and the later values stay exact.
    expect(text).toContain("9007199254740993.001");
    expect(text).toContain("12.50");
  });

  it("reuses a saved definition as the start of a new version, not an in-place edit", () => {
    // Given the saved definition version 2, grouped by currency and summing balance_minor.
    // When the editor renders from it.
    const html = render(<SummaryDefinitionEditor path="summaries/balances" datasetId="accounts"
      properties={["currency", "balance_minor"]} version={summaryVersion} onSaved={vi.fn()} />);
    // Then the saved grouping is prefilled as its own row, and so is the measure's currency property.
    expect(only(html, "Remove grouping 1")).toBeDefined();
    expect(buttonsNamed(html, "Remove grouping 2")).toEqual([]);
    expect(occurrences(html, '<option value="currency" selected="">currency</option>')).toBe(2);
    // And the saved measures are prefilled.
    expect(html).toMatch(/<option value="balance_minor" selected="">balance_minor<\/option>/);
    expect(html).toMatch(/<input[^>]*value="Balance"/);
    expect(html).toMatch(/<option value="sum" selected="">Sum property<\/option>/);
    // And it offers only a new immutable version, closed until opened.
    expect(textOf(html)).toContain("Edit definition v2 as a new immutable version");
    expect(html).not.toMatch(/<details\b[^>]*\bopen/);
    expect(only(html, "Save new definition version")).toBeDefined();
  });
});

describe("the insights dashboard surfaces", () => {
  it("renders exact values, minor units and an accessible chart data table", () => {
    // Given a published bar panel of balances in minor units, filtered to USD.
    // When it renders.
    const html = render(<DashboardSummary panel={barPanel} run={summaryRun} definition={summaryVersion} />);
    const text = textOf(html);
    // Then the exact value, the publication time, the units, the currency and a captioned data table show.
    expect(text).toContain("9007199254740993.001");
    expect(text).toContain("2026-09-30T01:00:00Z");
    expect(text).toContain("Minor units (balance_minor)");
    expect(text).toContain("Currency: USD");
    expect(html).toMatch(/<caption\b[^>]*>Chart data table · Balance<\/caption>/);
    expect(text).toContain('currency: "USD" (string)');
    expect(buttons(html).some(button => button.text.includes("Inspect contributions"))).toBe(true);
    // And a newer published result is advised without replacing or naming it.
    const advised = textOf(render(<DashboardPanelView panel={barPanel}
      resolved={{...resolvedSummary, newer_run_id: "run-newer-9"}} />));
    expect(advised).toContain("A newer published result is available. This panel still uses its pinned run.");
    expect(advised).toContain("run-1");
    expect(advised).not.toContain("run-newer-9");
  });

  it("shows all-null monetary sums as no numeric values rather than zero", () => {
    // Given a group whose balances are all missing or null.
    const group = {...summaryGroup, measures: [{op: "sum" as const, name: "Balance", value: null, source_ids: [],
      missing_count: 2, null_count: 1}]};
    if (!summaryRun.result) throw new TypeError("Expected the fixture result");
    const run = {...summaryRun, result: {...summaryRun.result, groups: [group]}};
    // When the bar panel renders.
    const html = render(<DashboardSummary panel={barPanel} run={run} definition={summaryVersion} />);
    // Then no zero is shown and the exclusions are counted.
    expect(textOf(html)).toContain("No numeric values");
    expect(html).not.toMatch(/>0</);
    expect(textOf(html)).toContain("Missing excluded: 2 · null excluded: 1");
  });

  it("limits each page to 25 groups while retaining exact values", () => {
    // Given 26 USD groups.
    if (!summaryRun.result) throw new TypeError("Expected the fixture result");
    const groups = Array.from({length: 26}, (_, index) => ({...summaryGroup,
      keys: [...summaryGroup.keys, {property: "row", kind: "string" as const, value: `GROUP-${index}`}]}));
    // When the bar panel renders.
    const html = render(<DashboardSummary panel={barPanel} run={{...summaryRun, result: {...summaryRun.result, groups}}}
      definition={summaryVersion} />);
    // Then the first page holds 25 groups, with exact values, and the next page is offered.
    expect(html).toContain("GROUP-24");
    expect(html).not.toContain("GROUP-25");
    expect(textOf(html)).toContain("9007199254740993.001");
    expect(textOf(html)).toContain("Page 1 of 2");
    expect(disabled(only(html, "Next groups"))).toBe(false);
    expect(disabled(only(html, "Previous groups"))).toBe(true);
  });

  it("links a graph panel to at most ten graph seeds", () => {
    // Given a graph panel whose reader sees its twelve saved entities.
    // When it renders.
    const html = render(<DashboardPanelView panel={graphPanel} resolved={resolvedGraph} />);
    const text = textOf(html);
    // Then it says what the link opens and links the graph with the first ten entities.
    expect(text).toContain("Saved graph layout · 12 entities. Opens the current records you can read, not a historical snapshot.");
    expect(text).toContain("The graph opens with the first 10 of 12 entities.");
    expect(html).toMatch(/<a\b[^>]*href="\/graph\?seed=n1,n2,n3,n4,n5,n6,n7,n8,n9,n10"[^>]*>[^]*?Open in Graph[^]*?<\/a>/);
    // And with four entities all four are linked, without the first-ten sentence.
    const four = {...resolvedGraph, graph: {...graphState, nodes: graphState.nodes.slice(0, 4)}};
    const fewer = render(<DashboardPanelView panel={graphPanel} resolved={four} />);
    expect(textOf(fewer)).toContain("Saved graph layout · 4 entities.");
    expect(textOf(fewer)).not.toContain("The graph opens with the first 10");
    expect(fewer).toMatch(/href="\/graph\?seed=n1,n2,n3,n4"/);
    // And with none there is nothing to open.
    const empty = render(<DashboardPanelView panel={graphPanel}
      resolved={{...resolvedGraph, graph: {...graphState, nodes: []}}} />);
    expect(textOf(empty)).toContain("No entities in this saved layout.");
    expect(textOf(empty)).not.toContain("Open in Graph");
    expect(empty).not.toContain('href="/graph');
  });

  it("moves panels without altering their pinned runs", () => {
    // Given an editor of a version with two summary panels pinned to different runs.
    // DashboardEditor renders its panel rows itself, so the Move controls are in its own element tree.
    const first = tablePanel;
    const second = {...panelWith(1), run_id: "older-pinned-run"};
    const version = {...dashboardVersion, panels: [first, second]};
    let tree: unknown;
    function Harness() {
      const element = DashboardEditor({version, resolved: resolvedAll(version.panels), onSaved: vi.fn(), onCancel: vi.fn()});
      tree = element;
      return element;
    }
    renderToStaticMarkup(withSession(<Harness />));
    // When the first panel is moved down.
    const move = find(tree, "aria-label", "Move panel 1 down");
    if (typeof move?.props.onClick !== "function") throw new TypeError("Expected the Move panel 1 down control");
    (move.props.onClick as () => void)();
    // Then the draft holds the two panels swapped, each with its own pinned run, and the version is unchanged.
    expect(recorded.writes).toContainEqual([second, first]);
    expect(version.panels).toEqual([first, second]);
  });

  it("disables Add panel at twelve panels and keeps removal", () => {
    // Given an editor of a version with twelve panels.
    const panels = Array.from({length: 12}, (_, index) => panelWith(index));
    // When it renders.
    const html = render(<DashboardEditor version={{...dashboardVersion, panels}} resolved={resolvedAll(panels)}
      onSaved={vi.fn()} onCancel={vi.fn()} />);
    // Then no panel can be added and each one can still be removed.
    expect(disabled(only(html, "Add panel"))).toBe(true);
    expect(disabled(only(html, "Remove panel 12"))).toBe(false);
    expect(textOf(html)).toContain("12/12 panels");
  });

  it("never renders an unavailable-panel text", () => {
    // Given a version of two panels of which the reader is shown only the summary table.
    const shown = new Map([[tablePanel.id, resolvedSummary]]);
    // When the editor and the shown panel render.
    const editor = render(<DashboardEditor version={dashboardVersion} resolved={shown} onSaved={vi.fn()}
      onCancel={vi.fn()} />);
    const panel = render(<DashboardPanelView panel={tablePanel} resolved={resolvedSummary} />);
    // Then the panel she cannot see leaves no trace: no title, no placeholder and no count.
    for (const html of [editor, panel]) {
      expect(textOf(html)).not.toMatch(/unavailable/i);
      expect(html).not.toContain(graphPanel.title);
    }
    expect(editor).toContain(tablePanel.title);
    // And saving keeps the panels shown here as the next version.
    expect(textOf(editor)).toContain(SAVING);
    expect(disabled(only(editor, "Save new dashboard version"))).toBe(false);
  });
  it("opens only the measure's contributions when a bar is activated", () => {
    // Given a published bar panel of balances.
    let tree: unknown;
    function Harness() {
      const element = DashboardSummary({panel: barPanel, run: summaryRun, definition: summaryVersion});
      tree = element;
      return element;
    }
    renderToStaticMarkup(withSession(<Harness />));
    // When the USD bar is activated.
    control(tree, element => element.type === "button" && elementText(element).includes("Inspect contributions"))();
    // Then the source rows open with only the Balance contributions, not all three group rows.
    expect(recorded.writes).toEqual([["A-1"]]);
  });

  it("opens the same contributions from the chart data table's group control", () => {
    // Given the chart data table of the bar panel.
    const onSources = vi.fn();
    if (barPanel.kind !== "summary_bar") throw new TypeError("Expected the bar panel fixture");
    const tree = DashboardResultTable({groups: [summaryGroup], panel: barPanel, onSources});
    // When the group's own control is activated.
    control(tree, element => element.props.variant === "link")();
    // Then it opens the Balance contributions, as the bar does.
    expect(onSources).toHaveBeenCalledTimes(1);
    expect(onSources).toHaveBeenCalledWith(["A-1"]);
  });

  it("advances group pagination and clears old source details", () => {
    // Given a published table panel with 26 groups.
    if (!summaryRun.result) throw new TypeError("Expected the fixture result");
    const run = {...summaryRun, result: {...summaryRun.result, groups: Array.from({length: 26}, () => summaryGroup)}};
    let tree: unknown;
    function Harness() {
      const element = DashboardSummary({panel: tablePanel, run, definition: summaryVersion});
      tree = element;
      return element;
    }
    renderToStaticMarkup(withSession(<Harness />));
    // When Next groups is activated.
    control(tree, element => elementText(element) === "Next groups")();
    // Then the second page is chosen and any open source rows are closed.
    expect(recorded.writes).toEqual([1, null]);
  });
});
