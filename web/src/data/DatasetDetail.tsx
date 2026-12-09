import { useEffect, useId, useReducer, useRef, useState } from "react";
import { Link } from "react-router";
import { toast } from "sonner";
import { z } from "zod";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { saveBlob } from "../dashboard/download";
import { failureMessage } from "../entities/entityRequests";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { href } from "../router/routes";
import { Button } from "../ui/button";
import { Label } from "../ui/label";
import { whenText } from "./dataFormat";
import { DataRequests } from "./dataRequests";
import { datasetUploadSchema, mappingVersionSchema, revisionDecisionSchema, revisionSchema } from "./datasetContracts";
import type { Dataset, DatasetRevision, DatasetTypes, DatasetUpload, MappingRecipe, MappingVersion } from "./datasetContracts";
import { uploadProblem } from "./datasetMapping";
import { DatasetRevisionReview } from "./DatasetRevisionReview";
import type { RevisionAction } from "./DatasetRevisionReview";
import { downloadJoinReferenceSource } from "./joinReferences";
import type { ReferenceManifest } from "./joinContracts";
import type { DatasetOperation } from "./operationsContracts";
import { revisionTargetId } from "./operationsSummary";
import type { PipelineRef } from "./pipelineContracts";
import { PipelineImportMapping } from "./PipelineImportMapping";
import { blocksApproval, requiredWarningIds } from "./qualityContracts";
import { emptyRerun, rerunReducer } from "./rerunPreparation";
import { revisionApprovalPath, useApproval } from "./useApproval";
import type { CurrentVersion } from "./useCurrentVersion";
import { useDataRequest } from "./useDataRequest";

export const DATASET_LOAD_FAILED = "Unable to load this dataset. Check your connection and try again.";
const POLL_MS = 2000;
const revisionsSchema = z.array(revisionSchema);
const uploadsSchema = z.array(datasetUploadSchema);
const mappingsSchema = z.array(mappingVersionSchema);

const isActive = (revision: DatasetRevision) => revision.status === "queued" || revision.status === "running";
const isReviewable = (revision: DatasetRevision) => revision.status === "ready" || revision.status === "blocked";

function typeLabel(dataset: Dataset, types: DatasetTypes): string {
  const entries = dataset.kind === "object" ? types.object_types : types.link_types;
  return entries.find(entry => entry.id === dataset.type_id)?.label ?? dataset.type_id;
}

type CardProps = Omit<Parameters<typeof DatasetRevisionReview>[0], "eligibility" | "onReview"> & {
  readonly datasetId: string;
  readonly onDecide: (revision: DatasetRevision, action: RevisionAction, refresh: () => void) => void;
};

function RevisionCard({ datasetId, onDecide, ...props }: CardProps) {
  const eligibility = useApproval(isReviewable(props.revision) ? revisionApprovalPath(datasetId, props.revision.id) : null);
  return <DatasetRevisionReview {...props} eligibility={eligibility}
    onReview={action => onDecide(props.revision, action, eligibility.reload)} />;
}

export function DatasetDetail({ dataset, operation, types, endpoints, current, inspect, onChanged, onInspect }: {
  readonly dataset: Dataset; readonly operation: DatasetOperation | null; readonly types: DatasetTypes;
  readonly endpoints: readonly Dataset[]; readonly current: CurrentVersion; readonly inspect: string;
  readonly onChanged: () => void; readonly onInspect: (datasetId: string, revisionId: string) => void;
}) {
  const api = useApi();
  const id = useId();
  const base = `datasets/${encodeURIComponent(dataset.id)}`;
  const [uploads, setUploads] = useState<DatasetUpload[]>([]);
  const [mappings, setMappings] = useState<MappingVersion[]>([]);
  const [revisions, setRevisions] = useState<DatasetRevision[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [reload, setReload] = useState(0);
  const [preparation, dispatchRerun] = useReducer(rerunReducer, emptyRerun);
  const [file, setFile] = useState<File | null>(null);
  const [fileProblem, setFileProblem] = useState("");
  const [acknowledged, setAcknowledged] = useState("");
  const [warningAcks, setWarningAcks] = useState<string[]>([]);
  const [warningRevisionId, setWarningRevisionId] = useState("");
  const [previewNotice, setPreviewNotice] = useState("");
  const inspected = useRef("");
  const { run: request, busy, error, setError } = useDataRequest();
  const [retryable, setRetryable] = useState(false);
  const run = (task: (client: DataRequests) => Promise<void>, sendsRequestId = false) =>
    request(async client => { setRetryable(sendsRequestId); await task(client); });
  const { revision: rerun, uploadId } = preparation;
  const upload = uploads.find(item => item.id === uploadId) ?? (rerun ? undefined : uploads[0]);
  const active = revisions.some(isActive);

  useEffect(() => {
    const reader = new DataRequests(api);
    setLoadError("");
    void Promise.all([
      reader.get(`${base}/revisions`, revisionsSchema),
      reader.get(`${base}/uploads`, uploadsSchema),
      reader.get(`${base}/mappings`, mappingsSchema),
    ]).then(([nextRevisions, nextUploads, nextMappings]) => {
      if (!reader.active) return;
      setRevisions(nextRevisions ?? []);
      setUploads(nextUploads ?? []);
      setMappings(nextMappings ?? []);
      setLoading(false);
    }).catch(async (cause: unknown) => {
      const message = await failureMessage(cause, DATASET_LOAD_FAILED);
      if (!reader.active) return;
      setLoadError(message);
      setLoading(false);
    });
    return () => reader.stop();
  }, [api, base, reload]);

  useEffect(() => {
    if (!active) return;
    const reader = new DataRequests(api);
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      try {
        const next = await reader.get(`${base}/revisions`, revisionsSchema);
        if (!reader.active || next === null) return;
        setRevisions(next);
        if (next.some(isActive)) timer = setTimeout(() => void poll(), POLL_MS);
      } catch (cause: unknown) {
        const message = await errorMessage(cause);
        if (reader.active) setLoadError(`Preview polling stopped: ${message}. Refresh to resume.`);
      }
    };
    timer = setTimeout(() => void poll(), POLL_MS);
    return () => { reader.stop(); clearTimeout(timer); };
  }, [active, api, base, reload]);

  useEffect(() => {
    if (!inspect || inspected.current === inspect || !revisions.some(item => item.id === inspect)) return;
    const target = document.getElementById(revisionTargetId(inspect));
    if (!target) return;
    target.scrollIntoView({ block: "start" });
    target.focus();
    inspected.current = inspect;
  }, [inspect, revisions]);

  function storeRevision(next: DatasetRevision) {
    setRevisions(list => [next, ...list.filter(item => item.id !== next.id)].sort((a, b) => b.number - a.number));
  }
  function clearAcks() {
    setAcknowledged("");
    setWarningAcks([]);
    setWarningRevisionId("");
  }

  async function saveMapping(recipe: MappingRecipe): Promise<MappingVersion | null> {
    const saved: { value: MappingVersion | null } = { value: null };
    await run(async client => {
      saved.value = await client.post(`${base}/mappings`, recipe, mappingVersionSchema);
      const mapping = saved.value;
      if (mapping) setMappings(list => [mapping, ...list.filter(item => item.version !== mapping.version)]);
    }, true);
    return saved.value;
  }

  function preview(target: DatasetUpload, mappingVersion: number, pipeline: PipelineRef | null) {
    const version = current.version;
    if (version === null) return;
    void run(async client => {
      const next = await client.post(`${base}/previews`, { upload_id: target.id, mapping_version: mappingVersion,
        expected_version: version, pipeline }, revisionSchema);
      if (!next) return;
      storeRevision(next);
      setPreviewNotice(next.status === "approved" ? `No new revision: these inputs match approved revision ${next.number}. `
        + "Choose a different upload, mapping or pipeline to prepare a new review." : "");
      clearAcks();
      dispatchRerun({ type: "cancel" });
      client.forget(`${base}/previews`);
    }, true);
  }

  function decide(revision: DatasetRevision, action: RevisionAction, refresh: () => void) {
    if (acknowledged !== revision.id) return;
    const warnings = requiredWarningIds(revision.quality_report);
    if (action === "approve" && (blocksApproval(revision.quality_report)
      || warnings.some(item => warningRevisionId !== revision.id || !warningAcks.includes(item)))) return;
    const decision = revisionDecisionSchema.omit({ request_id: true }).parse({ ...revision, acknowledged: true,
      quality_report_digest: revision.quality_report?.digest ?? null,
      acknowledged_warning_ids: action === "approve" ? warnings : [] });
    void run(async client => {
      const next = await client.post(`${base}/revisions/${encodeURIComponent(revision.id)}/${action}`, decision, revisionSchema);
      if (!next) return;
      storeRevision(next);
      clearAcks();
      toast.success(action === "approve" ? "Revision approved" : "Revision rejected");
      onChanged();
      current.reload();
      refresh();
    }, true);
  }

  function cancel(revision: DatasetRevision) {
    void run(async client => {
      const next = await client.send(`${base}/revisions/${encodeURIComponent(revision.id)}/cancel`, null, revisionSchema);
      if (!next) return;
      storeRevision(next);
      client.forget(`${base}/previews`);
    });
  }

  function download(revision: DatasetRevision) {
    void run(async client => {
      const result = await client.download(`${base}/uploads/${encodeURIComponent(revision.upload_id)}/source`);
      if (!result) return;
      saveBlob(result.blob, uploads.find(item => item.id === revision.upload_id)?.filename ?? `revision-${revision.number}-source`);
    });
  }

  function referenceDownload(reference: ReferenceManifest) {
    void run(async client => {
      const source = await downloadJoinReferenceSource(client, reference);
      if (source) saveBlob(source.blob, source.filename);
    });
  }

  function sendUpload() {
    if (!file || uploadProblem(file)) return;
    void run(async client => {
      const next = await client.upload(`${base}/uploads`, file, datasetUploadSchema);
      if (!next) return;
      setUploads(list => [next, ...list.filter(item => item.id !== next.id)]);
      dispatchRerun({ type: "upload", uploadId: next.id });
      clearAcks();
    });
  }

  const shownError = error || loadError;
  const upstream = operation?.upstream ?? null;
  const summaries = operation?.summary_consumers ?? [];
  return (
    <section aria-label={`Dataset ${dataset.name}`} aria-busy={busy || loading}
      className="flex flex-col gap-6 rounded-lg border border-border bg-card p-6">
      <div className="flex items-start justify-between gap-4">
        <div className="flex flex-col gap-1">
          <h2 className="text-lg font-semibold">{dataset.name}</h2>
          <p className="text-sm text-muted-foreground">{dataset.kind === "object" ? "Objects" : "Relationships"} · {typeLabel(dataset,
            types)} · type v{dataset.type_version}</p>
          <p className="font-mono text-xs text-muted-foreground">Dataset ID {dataset.id}</p>
        </div>
        <Button type="button" variant="outline" disabled={busy} onClick={() => {
          clearAcks();
          setReload(value => value + 1);
          onChanged();
        }}>Refresh dataset</Button>
      </div>
      <p className="text-sm text-muted-foreground">Each source ID belongs to this dataset. Matching names in another dataset do
        not merge identities.</p>
      {upstream && (
        <div className="flex flex-col gap-1 text-sm">
          <p>Upstream: {upstream.dataset_name}, pinned revision {upstream.revision_number}.</p>
          {upstream.newer_available && <p role="status" className="text-muted-foreground">Newer approved
            revision {upstream.latest_revision_number} available. Select it in the recipe and save a new pipeline version.</p>}
        </div>
      )}
      {!!operation?.downstream.length && (
        <div className="flex flex-wrap gap-2">
          {operation.downstream.map(consumer => (
            <Button key={`${consumer.dataset_id}-${consumer.revision_id}`} type="button" variant="outline" size="sm"
              onClick={() => onInspect(consumer.dataset_id, consumer.revision_id)}>
              {`Inspect ${consumer.dataset_name} · revision ${consumer.revision_number}`}
            </Button>
          ))}
        </div>
      )}
      {!!summaries.length && (
        <p className="text-sm">Used by summaries: {[...new Set(summaries.map(item => item.summary_name))].join(", ")}{" "}
          <Link className="text-primary underline-offset-4 hover:underline" to={href("insights", { tab: "summaries" })}>
            Open Summaries & dashboards</Link></p>
      )}
      {shownError && (
        <div role="alert" className="flex flex-col gap-1 rounded-md border border-destructive/40 p-3 text-sm text-destructive">
          <p>{shownError}</p>
          {error && retryable && <p>If a response was lost, retry the same action; it reuses its request ID.</p>}
        </div>
      )}
      {previewNotice && <p role="status" className="text-sm">{previewNotice}</p>}
      {loading && <p role="status" className="text-sm text-muted-foreground">Loading dataset history…</p>}
      {busy && <p role="status" className="text-sm text-muted-foreground">Request in progress…</p>}
      {!loading && !loadError && <>
        {rerun && (
          <div role="status" className="flex flex-col gap-2 rounded-md border border-border bg-muted/30 p-4 text-sm">
            <h3 className="font-semibold">Prepare rerun of revision {rerun.number}</h3>
            <p>Prefilled from the exact pinned upload, mapping version {rerun.mapping_version}, and {rerun.pipeline
              ? `pipeline ${rerun.pipeline.pipeline_id} version ${rerun.pipeline.version}` : "original rows without a pipeline"}.
              Select replacements explicitly below. If the source, mapping, pipeline, reference and active policy still match the
              latest approved revision, preview reuses that publication. A changed selection creates a new reviewable revision;
              preview never publishes evidence.</p>
            <p className="font-mono text-xs">Pinned upload {rerun.upload_id} · source SHA-256 {rerun.source_sha256}</p>
            {!uploads.some(item => item.id === rerun.upload_id) && <p role="alert" className="text-destructive">The pinned upload
              is unavailable in this workspace. Choose a replacement upload before previewing.</p>}
            {!mappings.some(item => item.version === rerun.mapping_version) && <p role="alert" className="text-destructive">The
              pinned mapping version is unavailable. Select or save a replacement mapping explicitly.</p>}
            <div><Button type="button" variant="outline" size="sm" onClick={() => dispatchRerun({ type: "cancel" })}>
              Cancel rerun preparation</Button></div>
          </div>
        )}
        <section aria-label="Upload source file" className="flex flex-col gap-3">
          <h3 className="text-base font-semibold">1. Upload a source file</h3>
          <p className="text-sm text-muted-foreground">UTF-8 CSV with a header or a JSON array of objects. At most 2 MiB, 1,000
            rows and 100 fields. The original bytes and their hash are kept. Staged rows never reach the graph, search or the
            co-pilot.</p>
          <p className="text-sm text-muted-foreground">Approved values from an upload carry the uploader's Team as their data
            source.</p>
          <div className="flex items-end gap-3">
            <div className="flex flex-col gap-1.5">
              <Label htmlFor={`${id}-file`}>CSV or JSON file</Label>
              <input id={`${id}-file`} type="file" accept=".csv,.json,text/csv,application/json" disabled={busy}
                className="text-sm file:mr-3 file:rounded-md file:border file:border-border file:bg-transparent file:px-3 file:py-1 file:text-sm file:text-foreground"
                onChange={event => {
                  const selected = event.target.files?.[0] ?? null;
                  setFile(selected);
                  setFileProblem(selected ? uploadProblem(selected) : "");
                  setError("");
                }} />
            </div>
            <Button type="button" disabled={busy || !file || fileProblem !== ""} onClick={sendUpload}>Upload source</Button>
          </div>
          {fileProblem && <p role="alert" className="text-sm text-destructive">{fileProblem}</p>}
          {!!uploads.length && (
            <div className="flex flex-col gap-1.5">
              <Label htmlFor={`${id}-upload`}>Uploaded file</Label>
              <select id={`${id}-upload`} className={SELECT_CLASS} value={upload?.id ?? ""} disabled={busy} onChange={event => {
                dispatchRerun({ type: "upload", uploadId: event.target.value });
                clearAcks();
              }}>
                {rerun && !uploads.some(item => item.id === rerun.upload_id) && <option value="">Choose replacement upload</option>}
                {uploads.map(item => (
                  <option key={item.id} value={item.id}>{`${item.filename} · ${item.row_count} rows · ${whenText(item.created_at)}`}</option>
                ))}
              </select>
            </div>
          )}
          {upload && <p className="font-mono text-xs text-muted-foreground">Source SHA-256 {upload.source_sha256} · {upload.size_bytes}
            {" "}bytes</p>}
        </section>
        {upload && (
          <PipelineImportMapping dataset={dataset} upload={upload} types={types} endpoints={endpoints} mappings={mappings}
            busy={busy || active} initialMappingVersion={rerun?.mapping_version} initialPipeline={rerun?.pipeline}
            previewBlocked={current.version === null ? "Loading the workspace version…" : ""}
            onSave={saveMapping} onPreview={(mappingVersion, pipeline) => preview(upload, mappingVersion, pipeline)} />
        )}
      </>}
      <section aria-label="Revisions" className="flex flex-col gap-4">
        <h3 className="text-base font-semibold">4. Revisions</h3>
        {inspect && !loading && !revisions.some(item => item.id === inspect) && <p role="status" className="text-sm">There is no
          revision with this ID, or you can't open it.</p>}
        {!loading && !loadError && !revisions.length && <p className="text-sm text-muted-foreground">No revisions yet. Upload a
          file and save its mapping to prepare the first preview.</p>}
        {revisions.map(revision => (
          <RevisionCard key={revision.id} datasetId={dataset.id} revision={revision}
            source={uploads.find(item => item.id === revision.upload_id) ?? null} version={current.version} busy={busy}
            acknowledged={acknowledged === revision.id}
            warningAcks={warningRevisionId === revision.id ? warningAcks : []}
            onWarningAck={(check, checked) => {
              setWarningAcks(list => {
                const prior = warningRevisionId === revision.id ? list : [];
                return checked ? [...new Set([...prior, check])] : prior.filter(item => item !== check);
              });
              setWarningRevisionId(revision.id);
            }}
            onAcknowledge={value => {
              setAcknowledged(value ? revision.id : "");
              if (!value) setWarningAcks([]);
            }}
            onPrepareRerun={() => {
              dispatchRerun({ type: "prepare", revision });
              clearAcks();
              setPreviewNotice("");
            }}
            onReferenceDownload={referenceDownload} onDecide={decide} onCancel={() => cancel(revision)}
            onDownload={() => download(revision)} />
        ))}
      </section>
    </section>
  );
}
