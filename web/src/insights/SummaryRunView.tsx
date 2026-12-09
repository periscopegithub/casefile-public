import { useEffect, useState } from "react";
import { toast } from "sonner";
import type { DatasetRevision } from "../data/datasetContracts";
import { whenText } from "../data/dataFormat";
import { GatedButton } from "../data/GatedButton";
import { useApproval } from "../data/useApproval";
import type { Eligibility } from "../data/useApproval";
import { useDataRequest } from "../data/useDataRequest";
import { ValueText } from "../data/ValueText";
import { Badge } from "../ui/badge";
import { Button } from "../ui/button";
import { MutationStatus } from "./MutationStatus";
import { summaryApprovalPath, summaryPath } from "./summaryApi";
import { summaryRunSchema } from "./summaryContracts";
import type { SummaryRun } from "./summaryContracts";
import { summaryCanPublish, summaryDecision, summaryRunTarget } from "./summaryHelpers";
import { SummaryQualityReport } from "./SummaryQualityReport";
import { SummaryResults } from "./SummaryResults";
import { useInsightsMutation } from "./useInsightsMutation";

export type SummaryReview = "approve" | "reject";

export const SUMMARY_STALE = "The workspace version changed. Prepare a new preview before publication.";
const ACKNOWLEDGE = "I inspected this exact result, input, source lineage and historical quality report.";
const CHECKBOX = "size-4 accent-primary";

const isReviewable = (run: SummaryRun) => run.status === "ready" || run.status === "blocked";

export function SummaryReviewControls({ run, currentVersion, eligibility, locked, acknowledged, onAcknowledge, onReview }: {
  readonly run: SummaryRun; readonly currentVersion: number | null; readonly eligibility: Eligibility;
  readonly locked: boolean; readonly acknowledged: boolean; readonly onAcknowledge: (value: boolean) => void;
  readonly onReview: (action: SummaryReview) => void;
}) {
  if (!isReviewable(run)) return null;
  const stale = currentVersion !== null && currentVersion !== run.expected_version;
  const publishable = currentVersion !== null && acknowledged && !locked && summaryCanPublish(run, currentVersion);
  const rejectable = currentVersion !== null && acknowledged && !locked && !stale;
  return (
    <div className="flex flex-col gap-3 rounded-md border border-border bg-muted/30 p-4 text-sm">
      <p>Publication binds this definition version, input revision, source snapshot, historical quality report, engine, result
        and lineage hashes to the expected workspace version. It creates an analytical result only; it adds no graph entities
        or source assertions.</p>
      {eligibility.status === "loading" && <p role="status" className="text-muted-foreground">Checking who can approve…</p>}
      {eligibility.status === "error" && (
        <div role="alert" className="flex items-center gap-3 text-destructive">
          <p>{eligibility.error}</p>
          <Button type="button" variant="outline" size="sm" onClick={eligibility.reload}>Retry</Button>
        </div>
      )}
      {eligibility.status === "ready" && !eligibility.can_approve && (
        <div>
          <GatedButton label={run.status === "ready" ? "Publish summary result" : "Reject summary result"}
            reason={eligibility.reason ?? ""} />
        </div>
      )}
      {eligibility.status === "ready" && eligibility.can_approve && <>
        {stale && <p role="alert" className="text-destructive">{SUMMARY_STALE}</p>}
        <label className="flex items-center gap-2">
          <input type="checkbox" className={CHECKBOX} checked={acknowledged} disabled={locked}
            onChange={event => onAcknowledge(event.target.checked)} />
          {ACKNOWLEDGE}
        </label>
        <div className="flex gap-2">
          <Button type="button" disabled={!publishable} onClick={() => { if (publishable) onReview("approve"); }}>
            Publish summary result
          </Button>
          <Button type="button" variant="outline" disabled={!rejectable} onClick={() => { if (rejectable) onReview("reject"); }}>
            Reject summary result
          </Button>
        </div>
      </>}
    </div>
  );
}

function Bindings({ run, input, currentVersion, active }: {
  readonly run: SummaryRun; readonly input: DatasetRevision | undefined; readonly currentVersion: number | null;
  readonly active: boolean;
}) {
  const hashes: readonly (readonly [string, string | null])[] = [
    ["Definition SHA-256", run.definition_sha256], ["Manifest SHA-256", run.manifest_sha256],
    ["Source lineage SHA-256", run.source_lineage_sha256], ["Result SHA-256", run.result_sha256],
    ["Group lineage SHA-256", run.lineage_sha256],
  ];
  const rows: readonly (readonly [string, string, boolean])[] = [
    ["Input revision", `${input ? `Revision ${input.number} · ` : ""}${run.input_revision_id}`, false],
    ["Summary engine", run.engine_version, false],
    ["Expected workspace version", `${run.expected_version} · current ${currentVersion ?? "…"}`, false],
    ...hashes.map(([term, value]) => [term, value ?? (active ? "Pending" : "Unavailable"), true] as const),
  ];
  return (
    <dl aria-label="Review bindings" className="grid grid-cols-[220px_1fr] gap-x-4 gap-y-1.5 text-sm">
      {rows.map(([term, value, code]) => (
        <div key={term} className="contents">
          <dt className="text-muted-foreground">{term}</dt>
          <dd className="min-w-0 break-all">{code ? <code className="font-mono text-xs">{value}</code> : value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function SummaryRunView({ run, runs, revisions, currentVersion, summaryId, onUpdated, onPrepare, onLink }: {
  readonly run: SummaryRun; readonly runs: readonly SummaryRun[]; readonly revisions: readonly DatasetRevision[];
  readonly currentVersion: number | null; readonly summaryId: string;
  readonly onUpdated: (run: SummaryRun) => void; readonly onPrepare: (run: SummaryRun) => void;
  readonly onLink?: (run: SummaryRun) => void;
}) {
  const [acknowledged, setAcknowledged] = useState(false);
  useEffect(() => setAcknowledged(false), [currentVersion, run.id, run.result_sha256, run.source_lineage_sha256,
    run.manifest_sha256, run.definition_sha256, run.lineage_sha256]);
  const eligibility = useApproval(isReviewable(run) ? summaryApprovalPath(summaryId, run.id) : null);
  const mutation = useInsightsMutation(summaryRunSchema, updated => {
    if (updated.status === "published") toast.success("Summary result published");
    if (updated.status === "rejected") toast.success("Summary result rejected");
    onUpdated(updated);
  });
  const cancellation = useDataRequest();
  const active = run.status === "queued" || run.status === "running";
  const input = revisions.find(item => item.id === run.input_revision_id);
  const newer = revisions.filter(item => item.status === "approved" && item.dataset_id === run.dataset_id
    && (!input || item.number > input.number)).sort((a, b) => b.number - a.number)[0];
  const runPath = `${summaryPath(summaryId)}/runs/${encodeURIComponent(run.id)}`;
  return (
    <article id={summaryRunTarget(run.id)} tabIndex={-1} aria-label={`Summary run ${run.id}`}
      className="flex flex-col gap-4 rounded-lg border border-border bg-card p-4 outline-none focus-visible:ring-2 focus-visible:ring-ring">
      <div className="flex items-center gap-3">
        <h3 className="text-base font-semibold">{`Definition v${run.definition_version} · ${run.status}`}</h3>
        <Badge variant="outline">{run.status}</Badge>
      </div>
      <p className="text-sm text-muted-foreground">Prepared by {run.created_by} · {whenText(run.created_at)} · run {run.id}</p>
      <Bindings run={run} input={input} currentVersion={currentVersion} active={active} />
      {run.input_manifest && (
        <details className="rounded-md border border-border p-3 text-sm">
          <summary className="cursor-pointer font-medium">Exact approved input manifest, mapping and reference pins</summary>
          <div className="mt-2"><ValueText value={run.input_manifest} /></div>
        </details>
      )}
      {newer && input && <p role="status" className="text-sm text-muted-foreground">Newer approved input revision {newer.number} is
        available. This run keeps revision {input.number}; Prepare rerun retains its pins until you choose otherwise.</p>}
      <SummaryQualityReport run={run} />
      {active && <p role="status" className="text-sm text-muted-foreground">
        {`Persistent preview job ${run.job_id} is ${run.status}. This view polls while work is active.`}</p>}
      {!!run.errors.length && (
        <div role="alert" className="rounded-md border border-destructive/40 p-3 text-sm text-destructive">
          <ul className="flex flex-col gap-1">{run.errors.map((error, index) => <li key={index}>{error}</li>)}</ul>
        </div>
      )}
      {run.status === "failed" && <p role="alert" className="text-sm text-destructive">Preview failed. Prepare another run after
        correcting the reported problem.</p>}
      {run.status === "cancelled" && <p className="text-sm text-muted-foreground">This preview was cancelled; nothing was
        published.</p>}
      <SummaryResults key={run.result_sha256 ?? run.id} run={run} runs={runs} />
      {run.reviewed_by && <p className="text-sm text-muted-foreground">Reviewed by {run.reviewed_by}
        {run.reviewed_at ? ` · ${whenText(run.reviewed_at)}` : ""} · applied workspace version {run.applied_version ?? "none"}</p>}
      {run.publication_id && <p className="text-sm">Publication {run.publication_id}. Original evidence and earlier results remain
        retained.</p>}
      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" disabled={mutation.locked || cancellation.busy} onClick={() => onPrepare(run)}>
          Prepare rerun
        </Button>
        {onLink && <Button type="button" variant="outline" onClick={() => onLink(run)}>Link to this run</Button>}
        {active && (
          <Button type="button" variant="outline" disabled={cancellation.busy} onClick={() => void cancellation.run(async client => {
            const updated = await client.send(`${runPath}/cancel`, null, summaryRunSchema);
            if (updated) onUpdated(updated);
          })}>Cancel summary preview</Button>
        )}
      </div>
      {cancellation.error && <p role="alert" className="text-sm text-destructive">{cancellation.error}</p>}
      <SummaryReviewControls run={run} currentVersion={currentVersion} eligibility={eligibility} locked={mutation.locked}
        acknowledged={acknowledged} onAcknowledge={setAcknowledged} onReview={action => {
          const payload = summaryDecision(run);
          setAcknowledged(false);
          mutation.submit({ path: `${runPath}/${action}`, payload });
        }} />
      <MutationStatus {...mutation} />
    </article>
  );
}
