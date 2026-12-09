import { isValidElement } from "react";
import type { ReactElement } from "react";
import { renderToReadableStream, renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { AnswerOrigin, ProposalDraft } from "../proposals/proposalDraft";
import { AnalyticalAnswer } from "./AnalyticalAnswer";
import type { AnalyticalResult } from "./analyticalContracts";
import {exerciseAnalyticalReferenceActions} from './analyticalAnswerBrowser.testSupport';
import { analyticalResult, withSession } from "./analyticalTestFixtures";
import { citationNumbers, citedReferences, draftSources } from "./referenceText";

const allCited = {...analyticalResult, limitations: [...analyticalResult.limitations, 'Compare [[comparison-hash]].']};
const ledger = (id: string, locator: string) => ({ kind: "evidence" as const, id, evidence_id: `E-${id}`, locator, quote: `Quote at ${locator}` });
const readingOrder: AnalyticalResult = { ...analyticalResult, interpretation: "The ledger [[ev-3]] lists two transfers [[ev-1]].",
  claims: [{ interpretation: "The second transfer has no invoice [[ev-2]].", reference_ids: ["ev-2", "ev-1"] }], limitations: [],
  references: [ledger("ev-1", "Ledger line 4"), ledger("ev-2", "Ledger line 9"), ledger("ev-3", "Ledger page 1")] };
function buttons(node: unknown): ReactElement<Record<string, unknown>>[] {
  if (Array.isArray(node)) return node.flatMap(buttons);
  if (!isValidElement<Record<string, unknown>>(node)) return [];
  return [...(node.type === "button" ? [node] : []), ...buttons(node.props.children)];
}
const origin: AnswerOrigin = { kind: "assistant", conversation_id: "conversation-7", turn_id: "turn-9", sequence: 4 };
function claimDrafts(result: AnalyticalResult, answer?: AnswerOrigin) {
  const drafts: ProposalDraft[] = []; let tree: unknown;
  function Harness() {
    const element = AnalyticalAnswer({ result, canDraft: true, origin: answer, onReference: vi.fn(),
      onPropose: draft => { drafts.push(draft); } });
    tree = element; return element;
  }
  renderToStaticMarkup(withSession(<Harness />));
  for (const button of buttons(tree)) if (typeof button.props.onClick === "function") button.props.onClick();
  return drafts;
}
describe("read-only analytical references", () => {
  const render = (node: ReactElement) => renderToStaticMarkup(withSession(node));
  it("numbers readable references, preserves exact quotes and decimals, and strips model HTML", async () => {
    const stream = await renderToReadableStream(withSession(<AnalyticalAnswer result={allCited} canDraft onReference={vi.fn()} onPropose={vi.fn()} />));
    await stream.allReady;
    const html = (await new Response(stream).text()).replaceAll('<!-- -->', '').replaceAll('<!--$-->', '').replaceAll('<!--/$-->', '');
    expect(html).toContain('aria-label="Model interpretation"'); expect(html).toContain('aria-label="Read-only server references"');
    expect(html).toContain("Reference 1 · Calculated summary · Balance"); expect(html).toContain('class="assistant-citation"');
    expect(html).not.toContain("[["); expect(html).not.toContain("summary-hash");
    expect(html).toContain("Unreviewed"); expect(html).not.toContain("&lt;b&gt;"); expect(html).not.toContain("<b>Unreviewed</b>");
    expect(html).toContain("9007199254740993.0100"); expect(html).toContain("9007199254740993.0101"); expect(html).toContain("0.0001");
    expect(html).toContain("Contributing: 2 · missing: 1 · null: 3");
    expect(html).toContain("Exact quote: &quot;an assertion&quot;, not a finding.");
    expect(html).toContain("Download original upload");
    expect(html.match(/minor units · USD/g)).toHaveLength(4); expect(html).not.toContain("$");
    expect(html).toContain("From · run-1"); expect(html).toContain("To · run-2");
    expect(html).not.toContain("Earlier · "); expect(html).not.toContain("Later · ");
  });
  it("numbers markers and the Sources list by first appearance while each marker keeps its reference", () => {
    const html = render(<AnalyticalAnswer result={readingOrder} canDraft={false} onReference={vi.fn()} onPropose={vi.fn()} />);
    expect([...html.matchAll(/aria-label="Reference (\d) · Evidence · ([^"]+)">\[(\d)\]/g)].map(match => [match[3], match[1], match[2]])).toEqual([
      ["1", "1", "Ledger page 1"], ["2", "2", "Ledger line 4"], ["3", "3", "Ledger line 9"], ["3", "3", "Ledger line 9"], ["2", "2", "Ledger line 4"]]);
    expect([...html.matchAll(/<section id="[^"]+-(\d)" tabindex="-1"><h4>([^<]+)<\/h4>/g)].map(match => [match[1], match[2]])).toEqual([
      ["2", "[1] Reference 1 · Evidence · Ledger page 1"], ["0", "[2] Reference 2 · Evidence · Ledger line 4"], ["1", "[3] Reference 3 · Evidence · Ledger line 9"]]);
  });
  it("says the Sources list holds Ontograph data, not text the AI wrote", () => {
    // Given an answer with cited references, when rendered, then its Sources list and records name Ontograph data and the record.
    const html = render(<AnalyticalAnswer result={readingOrder} canDraft={false} onReference={vi.fn()} onPropose={vi.fn()} />);
    expect(html).toContain("<summary>Sources (3)</summary>");
    expect(html).toContain("Quotes and values from Ontograph data, not written by the AI");
    expect(html.match(/From the record/g)).toHaveLength(3);
    expect(html).not.toMatch(new RegExp("\\bcas" + "es?\\b", "i"));
  });
  it("gives abstentions without cited claims their own neutral banner", () => {
    const answer = (claims: typeof analyticalResult.claims) => render(<AnalyticalAnswer
      result={{ ...analyticalResult, abstained: true, claims }} canDraft onReference={vi.fn()} onPropose={vi.fn()} />);
    const uncited = answer([]);
    expect(uncited).toContain('class="notice uncited"');
    expect(uncited).toContain("No cited claims · this response states limits or run details that have no citable reference.");
    expect(uncited).not.toContain("do not support a confident interpretation");
    const cited = answer(analyticalResult.claims);
    expect(cited).toContain("The available sources do not support a confident interpretation.");
    expect(cited).not.toContain("No cited claims");
    expect(render(<AnalyticalAnswer result={{ ...analyticalResult, claims: [] }} canDraft
      onReference={vi.fn()} onPropose={vi.fn()} />)).not.toContain("No cited claims");
  });
  it("explains an abstention under either unchanged sentence: what was searched and the pinned run that limited it", () => {
    const explainer = { tools: ["search_evidence", "search_evidence", "search_evidence", "inspect_summary"], objects: 0, runs: [{ summary_id: "balances", run_id: "run-1" }] };
    const lines = "<dl><dt>What was searched</dt><dd>Searched evidence 3 times</dd><dd>Read summaries 1 time</dd>"
      + "<dt>What limited it</dt><dd>Limited to pinned run balances</dd></dl>";
    const answer = (claims: typeof analyticalResult.claims) => render(<AnalyticalAnswer result={{ ...analyticalResult, abstained: true, claims }}
      explainer={explainer} canDraft onReference={vi.fn()} onPropose={vi.fn()} />);
    expect(answer(analyticalResult.claims)).toContain(`<p class="notice">The available sources do not support a confident interpretation.</p><div class="assistant-no-evidence">${lines}</div>`);
    expect(answer([])).toContain('<p class="notice uncited">No cited claims · this response states limits or run details that have no citable reference.</p>'
      + `<div class="assistant-no-evidence">${lines}</div>`);
    for (const html of [answer([]), answer(analyticalResult.claims)]) expect(html).not.toMatch(/withh|hidden|restrict|permission|redact/i);
  });
  it("adds no explainer to an answer that did not abstain, and names the attached objects or everything readable for an AI turn", () => {
    const explain = (objects: number, abstained = true) => render(<AnalyticalAnswer result={{ ...analyticalResult, abstained }}
      explainer={{ tools: [], objects, runs: [] }} canDraft onReference={vi.fn()} onPropose={vi.fn()} />);
    expect(explain(2, false)).not.toContain("assistant-no-evidence");
    expect(explain(2)).toContain('<div class="assistant-no-evidence"><dl><dt>What limited it</dt><dd>Limited to 2 attached objects</dd></dl></div>');
    expect(explain(0)).toContain('<div class="assistant-no-evidence"><dl><dt>What limited it</dt><dd>Everything you can read</dd></dl></div>');
    expect(render(<AnalyticalAnswer result={{ ...analyticalResult, abstained: true }} canDraft
      onReference={vi.fn()} onPropose={vi.fn()} />)).not.toContain("assistant-no-evidence");
  });
  it("labels count and numeric values without inferring a currency", () => {
    for (const unit of ["count", "numeric"] as const) {
      const result = { ...allCited, references: allCited.references.map(reference => reference.kind === "summary" || reference.kind === "comparison" ? { ...reference, unit, currency: null } : reference) };
      const html = render(<AnalyticalAnswer result={result} canDraft={false} onReference={vi.fn()} onPropose={vi.fn()} />);
      const label = unit === "count" ? "rows" : unit;
      expect(html).toContain(`9007199254740993.0100</code> ${label}`);
      expect(html).toContain(`0.0001</code> ${label}`); expect(html).not.toContain("minor units");
    }
  });
  it("uses the singular row for exactly one counted row", () => {
    const result = { ...allCited, references: allCited.references.map(reference => reference.kind === "comparison"
      ? { ...reference, unit: "count" as const, currency: null, earlier: 1, later: 2, difference: "-1" } : reference) };
    const html = render(<AnalyticalAnswer result={result} canDraft={false} onReference={vi.fn()} onPropose={vi.fn()} />);
    expect(html).toContain("1</code> row</dd>"); expect(html).toContain("2</code> rows</dd>"); expect(html).toContain("-1</code> row</dd>");
  });
  it("omits the server references section when nothing was cited", () => {
    const html = render(<AnalyticalAnswer result={{ ...analyticalResult, abstained: true, claims: [], references: [] }}
      canDraft onReference={vi.fn()} onPropose={vi.fn()} />);
    expect(html).not.toContain('aria-label="Read-only server references"');
    expect(html).not.toContain("Source quotes and calculated values below");
  });
  it("renders typed group values distinctly without exposing raw JSON", () => {
    const keys = [{ property: "region", kind: "missing", value: null }, { property: "note", kind: "null", value: null },
      { property: "label", kind: "string", value: "" }, { property: "active", kind: "boolean", value: false },
      { property: "level", kind: "number", value: "0" }];
    const result = { ...analyticalResult, references: analyticalResult.references.map(reference => reference.kind === "summary" ? { ...reference, group_key: JSON.stringify(keys) } : reference) };
    const html = render(<AnalyticalAnswer result={result} canDraft={false} onReference={vi.fn()} onPropose={vi.fn()} />);
    expect(html).toContain("region: Missing · note: Null · label: Empty string · active: false · level: 0");
    expect(html).not.toContain("&quot;kind&quot;");
  });
  it("opens the exact evidence and drafts a task with an empty human-authored title and the first evidence as its proof", async () => {
    const result=await exerciseAnalyticalReferenceActions();
    expect(result.evidence).toEqual(['E1']);
    expect(result.drafts).toEqual([{action:'create_task',title:'',proof:{evidence_id:'E1',quote:'Exact quote: "an assertion", not a finding.'}}]);
    expect(result.errors).toEqual([]);
  },15000);
  it("does not offer task drafts for source-only or unknown references", () => {
    const errors = vi.spyOn(console, 'error');
    const result = { ...analyticalResult, interpretation: "Unknown [[unknown-hash]]", claims: [{ interpretation: "Source", reference_ids: ["source-hash", "unknown-hash"] }] };
    const html = render(<AnalyticalAnswer result={result} canDraft onReference={vi.fn()} onPropose={vi.fn()} />);
    expect(html).not.toContain("Draft task"); expect(html).not.toContain("unknown-hash"); expect(html).toContain("Unavailable reference");
    expect(errors).not.toHaveBeenCalled(); errors.mockRestore();
  });
  it("drafts a task whose proof is a claim's first evidence by citation number, naming the answer's turn", () => {
    // readingOrder numbers ev-3, ev-1, ev-2; the claim cites ev-2 before ev-1.
    expect(claimDrafts(readingOrder, origin)).toStrictEqual([{ action: "create_task", title: "",
      proof: { evidence_id: "E-ev-1", quote: "Quote at Ledger line 4" }, origin }]);
    expect(claimDrafts(readingOrder)).toStrictEqual([{ action: "create_task", title: "", proof: { evidence_id: "E-ev-1", quote: "Quote at Ledger line 4" } }]);
  });
  it("quotes the first evidence citation, past a summary numbered before it", () => {
    // The interpretation cites the summary as [1] and the evidence as [2]; the claim adds the source as [3].
    const result = { ...analyticalResult, claims: [{ interpretation: "The balance and its record.", reference_ids: ["summary-hash", "source-hash", "evidence-hash"] }] };
    expect(claimDrafts(result, origin)).toStrictEqual([{ action: "create_task", title: "",
      proof: { evidence_id: "E1", quote: 'Exact quote: "an assertion", not a finding.' }, origin }]);
  });
  it("gives a draft no quote and no sources from an answer that cites only source or summary references", () => {
    const result = { ...analyticalResult, interpretation: "Read the calculation [[summary-hash]].",
      claims: [{ interpretation: "The balance and its source row.", reference_ids: ["summary-hash", "source-hash"] }] };
    const references = citedReferences(result);
    expect(references.map(reference => reference.kind)).toEqual(["source", "summary"]);
    expect(draftSources(references, citationNumbers(result), references.map((_, index) => index))).toStrictEqual({ evidenceIds: [] });
    expect(claimDrafts(result, origin)).toEqual([]);
  });
});
