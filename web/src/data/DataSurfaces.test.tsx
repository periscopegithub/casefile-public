import {isValidElement} from "react";
import type {ReactNode} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import {describe, expect, it, vi} from "vitest";
import {DatasetCreateForm} from "./DatasetCreateForm";
import {revisionSchema} from "./datasetContracts";
import type {DatasetRevision, DatasetUpload} from "./datasetContracts";
import {DatasetMappingForm} from "./DatasetMappingForm";
import {DatasetRevisionReview} from "./DatasetRevisionReview";
import {
  SEED_WARNINGS, buttonAttrs, buttons, eligible, joinReferenceFixture, joinRevisionFixture, joinRunFixture, joinStepFixture,
  pipelineDatasetFixture, pipelineFixture, pipelineRevisionFixture, pipelineTypesFixture, pipelineUploadFixture,
  qualityReportFixture, seedBatchFixture, textOf,
} from "./dataFixtures";
import {ImportBatchReview} from "./ImportBatchReview";
import {importBatchSchema} from "./importContracts";
import type {Batch} from "./importContracts";
import {JoinRevisionPreview} from "./JoinRevisionPreview";
import {PipelineJoinEditor} from "./PipelineJoinEditor";
import {inspectPipeline} from "./pipelineState";
import {PipelineStepEditor} from "./PipelineStepEditor";
import {qualityReportSchema} from "./qualityContracts";
import {NO_ELIGIBILITY} from "./useApproval";
import type {Eligibility} from "./useApproval";

const STALE = "Stale preview: the workspace version has changed. Refresh and prepare a new preview before approval.";

type ReviewProps = {
  readonly revision?: DatasetRevision; readonly source?: DatasetUpload | null; readonly version?: number | null;
  readonly busy?: boolean; readonly acknowledged?: boolean; readonly warningAcks?: readonly string[];
  readonly eligibility?: Eligibility; readonly onReferenceDownload?: (() => void) | null;
};

function review(props: ReviewProps = {}): string {
  const revision = props.revision ?? pipelineRevisionFixture;
  return renderToStaticMarkup(<DatasetRevisionReview revision={revision} source={props.source ?? null}
    version={props.version === undefined ? revision.expected_version : props.version} busy={props.busy ?? false}
    acknowledged={props.acknowledged ?? false} warningAcks={props.warningAcks ?? []} eligibility={props.eligibility ?? eligible}
    onWarningAck={vi.fn()} onAcknowledge={vi.fn()} onReview={vi.fn()} onCancel={vi.fn()} onDownload={vi.fn()}
    onPrepareRerun={vi.fn()} onReferenceDownload={props.onReferenceDownload ?? null} />);
}

function approveDisabled(html: string): boolean {
  const attrs = buttonAttrs(html, "Approve revision");
  if (attrs === null) throw new TypeError("Expected an Approve revision button");
  return attrs.includes('disabled=""');
}

function batchHtml(batch: Batch, options: {readonly acknowledged?: boolean; readonly busy?: boolean} = {}): string {
  return renderToStaticMarkup(<ImportBatchReview batch={batch} eligibility={eligible} busy={options.busy ?? false}
    acknowledged={options.acknowledged ?? false} onAcknowledge={vi.fn()} onAction={vi.fn()} onDownload={vi.fn()} />);
}

type LabelledProps = {readonly children?: ReactNode; readonly onClick?: () => void; readonly "aria-label"?: string};
function labelledCallbacks(node: ReactNode): ReadonlyMap<string, () => void> {
  const found = new Map<string, () => void>();
  const visit = (child: ReactNode) => {
    if (Array.isArray(child)) { child.forEach(visit); return; }
    if (!isValidElement<LabelledProps>(child)) return;
    const label = child.props["aria-label"];
    if (label && typeof child.props.onClick === "function") found.set(label, child.props.onClick);
    visit(child.props.children);
  };
  visit(node);
  return found;
}

describe("dataset surfaces", () => {
  it("does not offer deprecated types for a new dataset", () => {
    // Given an active and a deprecated object type.
    // When the new dataset form renders.
    const html = renderToStaticMarkup(<DatasetCreateForm types={pipelineTypesFixture} busy={false} onCreate={vi.fn()} />);
    // Then only the active type is offered, with its version.
    expect(html).toContain("Person · v1");
    expect(html).not.toContain("Old person");
    expect(buttonAttrs(html, "Create dataset")).toContain('disabled=""');
  });

  it("offers derived display names and mappings but only raw identifier options", () => {
    // Given a pipeline that derives names and codes from the upload's fields.
    const analysis = inspectPipeline(pipelineUploadFixture.fields, pipelineFixture.steps);
    // When the mapping form renders against its output.
    const html = renderToStaticMarkup(<DatasetMappingForm dataset={pipelineDatasetFixture} types={pipelineTypesFixture}
      upload={pipelineUploadFixture} endpoints={[]} mappings={[]} busy={false} onSave={vi.fn(async () => null)} onPreview={vi.fn()}
      pipelineFields={analysis.fields} consumedFields={analysis.consumed} />);
    // Then the source ID offers raw fields only, while display names and mappings offer derived ones.
    const sourceOptions = html.match(/Stable source ID field[\s\S]*?<\/select>/)?.[0];
    const displayOptions = html.match(/Display name field[\s\S]*?<\/select>/)?.[0];
    expect(sourceOptions).toBeDefined();
    expect(sourceOptions).not.toContain("full_name");
    expect(displayOptions).toContain("full_name");
    expect(html).toContain('aria-label="Map country_code"');
    expect(html).toContain('value="consumed"');
    expect(textOf(html)).toContain("Nationality · text · nullable");
  });

  it("renders native lookup pairs and typed scalar filter controls", () => {
    // Given the lookup and filter steps of the cleanup pipeline.
    const lookup = pipelineFixture.steps[4];
    const filter = pipelineFixture.steps[5];
    if (!lookup || !filter) throw new TypeError("Fixture steps missing");
    // When their editors render.
    const lookupHtml = renderToStaticMarkup(<PipelineStepEditor step={lookup} fields={["country_clean"]} onChange={vi.fn()} />);
    const filterHtml = renderToStaticMarkup(<PipelineStepEditor step={filter} fields={["include"]} onChange={vi.fn()} />);
    // Then lookups are editable pairs and filter values have typed controls.
    expect(lookupHtml).toContain('aria-label="Remove lookup singapore"');
    expect(lookupHtml).not.toContain("textarea");
    expect(filterHtml).toContain('value="yes"');
    expect(filterHtml).toContain('value="number"');
    expect(filterHtml).toContain('value="null"');
  });

  it("keeps the pinned revision selected while showing a newer approved revision", () => {
    // Given the pinned reference revision and a newer one.
    const references = [joinReferenceFixture, {...joinReferenceFixture, manifest: {...joinReferenceFixture.manifest,
      revision_id: "banks-r2"}, revision_number: 2, newer_revision_id: null}];
    // When the join editor renders.
    const html = renderToStaticMarkup(<PipelineJoinEditor step={joinStepFixture} rawFields={["bank_id", "account_id"]}
      references={references} onChange={vi.fn()} />);
    // Then the pinned revision stays selected and the newer one is announced.
    const selector = html.match(/Approved reference revision[\s\S]*?<\/select>/)?.[0];
    expect(selector).toMatch(/banks-r1[^>]+selected=""/);
    expect(selector).not.toMatch(/banks-r2[^>]+selected=""/);
    expect(html).toContain('role="status"');
    expect(html).toContain(joinReferenceFixture.manifest.snapshot_sha256);
  });

  it("offers only original fields as join keys and renders selected output controls", () => {
    // Given a join on an original field.
    // When the join editor renders.
    const html = renderToStaticMarkup(<PipelineJoinEditor step={joinStepFixture} rawFields={["bank_id", "account_id"]}
      references={[joinReferenceFixture]} onChange={vi.fn()} />);
    // Then the key offers original fields only, and the outputs and mode are shown.
    const keySelector = html.match(/Primary raw key[\s\S]*?<\/select>/)?.[0];
    expect(keySelector).toContain("bank_id");
    expect(keySelector).not.toContain("institution_name");
    expect(html).toContain('value="institution_name"');
    expect(textOf(html)).toContain("Display name ($display_name)");
    expect(html).toMatch(/<option[^>]*value="left"[^>]*selected=""/);
    expect(html).toContain('value="inner"');
  });

  it("retains an unavailable pinned choice rather than selecting another revision", () => {
    // Given a pinned reference the reader can't list.
    // When the join editor renders.
    const html = renderToStaticMarkup(<PipelineJoinEditor step={joinStepFixture} rawFields={["bank_id"]} references={[]}
      onChange={vi.fn()} />);
    // Then the pinned choice stays selected and is marked unavailable.
    expect(html).toMatch(/banks-r1[^>]+selected=""/);
    expect(html).toContain("(unavailable)");
    expect(html).toContain('value="institution_name"');
  });

  it.each(["left", "inner"] as const)("shows matches and exclusions for a %s join", mode => {
    // Given a join run with two matched and two unmatched rows.
    // When its review renders.
    const html = renderToStaticMarkup(<JoinRevisionPreview join={{...joinRunFixture, mode}} />);
    // Then matches, unmatched rows and the rows the join excluded are counted.
    expect(html).toMatch(/Matched rows<\/dt>\s*<dd[^>]*>2</);
    expect(html).toMatch(/Unmatched rows<\/dt>\s*<dd[^>]*>2</);
    expect(html).toMatch(new RegExp(`Excluded by join</dt>\\s*<dd[^>]*>${mode === "inner" ? 2 : 0}<`));
    const text = textOf(html);
    expect(text).toContain("Primary row 1");
    expect(text).toContain("B-1");
    expect(text).toContain("row 3");
    expect(text).toContain("3, 4");
    if (mode === "inner") expect(text).toContain("Records already in the graph and earlier evidence are kept.");
  });

  it("invokes separate primary and reference callbacks for each matched row", () => {
    // Given a join review with a callback for each source.
    const primary = vi.fn(); const reference = vi.fn();
    const tree = JoinRevisionPreview({join: joinRunFixture, onPrimaryDownload: primary, onReferenceDownload: reference});
    // When each row's controls are pressed.
    const callbacks = labelledCallbacks(tree);
    expect(callbacks.size).toBe(4);
    callbacks.get("Download primary source for row 1")?.();
    // Then each calls its own source's callback.
    expect(primary).toHaveBeenCalledTimes(1);
    expect(reference).not.toHaveBeenCalled();
    callbacks.get("Download reference source for primary row 2")?.();
    expect(reference).toHaveBeenCalledTimes(1);
  });

  it("disables all source controls while a request is busy", () => {
    // Given a join review while a request runs.
    const html = renderToStaticMarkup(<JoinRevisionPreview join={joinRunFixture} busy onPrimaryDownload={vi.fn()}
      onReferenceDownload={vi.fn()} />);
    // Then every source control is disabled.
    const sources = buttons(html).filter(button => /^Download (?:primary|reference) source$/.test(button.text));
    expect(sources).toHaveLength(4);
    expect(sources.every(button => button.attrs.includes('disabled=""'))).toBe(true);
  });

  it("propagates source controls through revision review and displays both row locators", () => {
    // Given a join revision with a reference download.
    // When its review renders.
    const html = review({revision: joinRevisionFixture, onReferenceDownload: vi.fn()});
    // Then the four source controls are enabled and both locators are shown, without links.
    const sources = buttons(html).filter(button => /^Download (?:primary|reference) source$/.test(button.text));
    expect(sources).toHaveLength(4);
    expect(sources.every(button => !button.attrs.includes('disabled=""'))).toBe(true);
    expect(textOf(html)).toContain("Primary locator: row 2");
    expect(textOf(html)).toContain("Reference row 2 · row 3");
    expect(html).not.toContain("href=");
  });

  it.each([
    ["queued", "Queued"], ["running", "Validating"], ["ready", "Ready for review"], ["blocked", "Blocked by validation"],
    ["approved", "Approved"], ["rejected", "Rejected"], ["cancelled", "Cancelled"], ["failed", "Preview failed"],
  ] as const)("labels each revision status %s", (status, label) => {
    // Given a revision in that status.
    const revision = revisionSchema.parse({...pipelineRevisionFixture, status});
    // When its review renders.
    const html = review({revision});
    // Then its heading names the status.
    const heading = html.match(/<h3\b[\s\S]*?<\/h3>/)?.[0] ?? "";
    expect(textOf(heading)).toContain(`Revision 1 · ${label}`);
  });

  it("blocks approval when the workspace has advanced", () => {
    // Given a preview against workspace version 7 after the workspace moved to 8.
    const revision = revisionSchema.parse({...pipelineRevisionFixture, expected_version: 7});
    // When an eligible approver who inspected it views it.
    const html = review({revision, version: 8, acknowledged: true});
    // Then they must prepare a fresh preview rather than approve stale data.
    expect(textOf(html)).toContain(STALE);
    expect(approveDisabled(html)).toBe(true);
    expect(approveDisabled(review({revision, version: 7, acknowledged: true}))).toBe(false);
  });

  it("shows exact review bindings and distinguishes missing from null in changes", () => {
    // Given a changed record with a value that was never stated and one that was null.
    const revision = revisionSchema.parse({...pipelineRevisionFixture, counts: {changed: 1}, changes: [{source_id: "p1",
      record_id: "o1", status: "changed", fields: [
        {field: "metadata", before_present: false, before: null, after_present: true, after: {nested: [null, false, 0, ""]}},
        {field: "nationality", before_present: true, before: null, after_present: true, after: "SG"}]}]});
    // When its review renders.
    const html = review({revision});
    // Then the bindings and the exact typed values are inspectable.
    const text = textOf(html);
    expect(text).toContain("Missing");
    expect(html).toMatch(/>null<\/pre>/);
    expect(text).toContain("false");
    expect(text).toContain(revision.source_sha256);
    expect(text).toContain(revision.preview_digest);
    expect(text).toContain("Expected workspace version");
    expect(html).not.toContain("[object Object]");
  });

  it("requires the failed warning acknowledgement before approval", () => {
    // Given a ready revision with a failed and an unevaluable warning.
    const revision = revisionSchema.parse({...pipelineRevisionFixture, quality_policy_version: 2, quality_report: qualityReportFixture});
    // When an eligible approver inspected it with no, one or both warnings acknowledged.
    const none = review({revision, acknowledged: true, warningAcks: []});
    const one = review({revision, acknowledged: true, warningAcks: ["warn-1"]});
    const both = review({revision, acknowledged: true, warningAcks: ["warn-1", "warn-2"]});
    // Then only both acknowledgements enable approval.
    expect(approveDisabled(none)).toBe(true);
    expect(approveDisabled(one)).toBe(true);
    expect(approveDisabled(both)).toBe(false);
    expect(textOf(both)).toContain("JSON /1");
    expect(textOf(both)).toContain("Expected:");
    expect(textOf(none)).toContain("Acknowledge warning (failed): Required bank");
  });

  it("requires acknowledgement of an unevaluable warning before approval", () => {
    // Given a ready revision whose only warning could not be evaluated.
    const report = qualityReportSchema.parse({...qualityReportFixture, results: qualityReportFixture.results
      .filter(result => result.check_id === "warn-1").map(result => ({...result, status: "not_evaluable"}))});
    const revision = revisionSchema.parse({...pipelineRevisionFixture, quality_policy_version: 2, quality_report: report});
    // When the approver has and has not acknowledged that warning.
    const pending = review({revision, acknowledged: true, warningAcks: []});
    const acknowledged = review({revision, acknowledged: true, warningAcks: ["warn-1"]});
    // Then the visible control and the required id match the server's non-passed set.
    expect(textOf(pending)).toContain("Acknowledge warning (not evaluable): Required bank");
    expect(approveDisabled(pending)).toBe(true);
    expect(approveDisabled(acknowledged)).toBe(false);
  });

  it("shows excluded original rows and before/after values beside review bindings", () => {
    // Given a ready pipeline revision and its upload.
    // When an eligible approver who inspected it views it.
    const html = review({source: pipelineUploadFixture, acknowledged: true});
    // Then the transformed values, the excluded row and the output binding are shown and approval is enabled.
    const text = textOf(html);
    expect(text).toContain("Mira Tan");
    expect(text).toContain("PL-003");
    expect(text).toContain(pipelineRevisionFixture.output_sha256 ?? "");
    expect(text).toContain("Step 6");
    expect(approveDisabled(html)).toBe(false);
    expect(buttonAttrs(html, "Approve revision")).not.toContain("aria-disabled");
  });

  it("says neither that rows are missing nor hidden when the reader sees fewer changes than the counts", () => {
    // Given a revision counting three new records of which the reader sees one.
    const revision = revisionSchema.parse({...pipelineRevisionFixture, counts: {new: 3}, changes: [{source_id: "PL-001",
      record_id: null, status: "new", fields: [{field: "full_name", before_present: false, before: null, after_present: true,
        after: "Mira Tan"}]}]});
    // When its review renders.
    const text = textOf(review({revision, source: pipelineUploadFixture}));
    // Then the counts and the whole-file run are stated as given, and apart from the fixed note about rows
    // left out of the uploaded file nothing says rows are missing, absent, hidden or withheld.
    expect(text).toContain("Whole-file run: 3 input rows → 2 output rows · 1 excluded rows");
    const fileNote = "Rows missing from this file stay in the graph.";
    expect(text).toContain(fileNote);
    const rest = text.split(fileNote).join(" ").toLowerCase();
    expect(rest).not.toMatch(/\b(rows?|records?)\b[^.]*\b(missing|absent|not shown)\b/);
    expect(rest).not.toMatch(/hidden|withheld|restricted|redacted/);
  });

  it("keeps exact reference bindings inspectable", () => {
    // Given a join revision and nobody's eligibility being asked.
    // When its review renders.
    const html = review({revision: joinRevisionFixture, acknowledged: true, eligibility: NO_ELIGIBILITY});
    // Then the reference hashes are shown and no decision control is.
    const text = textOf(html);
    expect(text).toContain(joinReferenceFixture.manifest.snapshot_sha256);
    expect(text).toContain(joinReferenceFixture.manifest.source_sha256);
    expect(text).not.toContain("Checking who can approve…");
    expect(buttonAttrs(html, "Approve revision")).toBeNull();
    expect(buttonAttrs(html, "Reject revision")).toBeNull();
  });
});

describe("import surfaces", () => {
  it("explains table mappings and initial creation when the diff is empty", () => {
    // Given a batch whose only mapping targets no object type and that lists no changes.
    const batch = importBatchSchema.parse({...seedBatchFixture, mappings: [{table: "Edge", object_type: null, columns: ["id"]}], changes: []});
    // When it renders.
    const text = textOf(batchHtml(batch));
    // Then the mapping table explains its targets and the counts stand for the changes.
    expect(text).toContain("Source table");
    expect(text).toContain("Target type");
    expect(text).toContain("Columns");
    expect(text).toContain("Link, value or schema record");
    expect(text).toContain("For a first import the counts above are the changes.");
  });

  it("keeps approval disabled when the batch includes errors even after acknowledgement", () => {
    // Given a batch with an error, acknowledged by an eligible approver.
    const html = batchHtml(importBatchSchema.parse({...seedBatchFixture, errors: ["Invalid mapping"]}), {acknowledged: true});
    // Then approval stays disabled and the error is announced.
    expect(buttonAttrs(html, "Approve import")).toContain('disabled=""');
    expect(html).toContain('role="alert"');
    expect(textOf(html)).toContain("Invalid mapping");
  });

  it.each([["ready", "Approve import"], ["approved", "Roll back import"]] as const)("requires a checkbox for %s actions", (status, label) => {
    // Given a batch whose action an eligible approver has not acknowledged.
    const html = batchHtml(importBatchSchema.parse({...seedBatchFixture, status}));
    // Then the action waits for the checkbox.
    expect(html).toContain('type="checkbox"');
    expect(html).not.toContain('checked=""');
    expect(buttonAttrs(html, label)).toContain('disabled=""');
    // And once acknowledged it is enabled, unless a request is running.
    expect(buttonAttrs(batchHtml(importBatchSchema.parse({...seedBatchFixture, status}), {acknowledged: true}), label))
      .not.toContain('disabled=""');
    expect(buttonAttrs(batchHtml(importBatchSchema.parse({...seedBatchFixture, status}), {acknowledged: true, busy: true}), label))
      .toContain('disabled=""');
  });

  it.each(["blocked", "rolled_back"] as const)("offers no decision for %s", status => {
    // Given a batch with no action.
    const html = batchHtml(importBatchSchema.parse({...seedBatchFixture, status}), {acknowledged: true});
    // Then it offers no checkbox and no decision.
    expect(html).not.toContain('type="checkbox"');
    expect(buttonAttrs(html, "Approve import")).toBeNull();
    expect(buttonAttrs(html, "Roll back import")).toBeNull();
    expect(buttonAttrs(html, "Download source SQL")).not.toBeNull();
    expect(buttonAttrs(html, "Download canonical JSON")).not.toBeNull();
  });

  it("shows the seed warnings and labelled counts", () => {
    // Given the seed batch.
    // When it renders.
    const text = textOf(batchHtml(seedBatchFixture));
    // Then the warnings are verbatim and the counts, mapping version and proposer are labelled.
    for (const warning of SEED_WARNINGS) expect(text).toContain(warning);
    expect(text).toContain("Candidate values");
    expect(text).toContain("Data sources");
    expect(text).toContain("Mapping ontograph-seed-v1");
    expect(text).toContain("Proposed by ben");
    expect(text).toContain("Source SHA-256");
  });
});
