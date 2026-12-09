import { useCallback, useRef, useState } from "react";
import { Link } from "react-router";
import { z } from "zod";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { Button } from "../ui/button";
import { datasetSchema, datasetUploadSchema } from "./datasetContracts";
import type { DatasetUpload } from "./datasetContracts";
import { DatasetPicker } from "./DatasetPicker";
import { whenText } from "./dataFormat";
import { dataHref, useDataUrl } from "./dataUrl";
import { PipelineEditor } from "./PipelineEditor";
import type { PipelineSelection } from "./PipelineEditor";
import { Field } from "./PipelineValueEditor";
import { useLoad } from "./useLoad";

const DATASETS = z.array(datasetSchema);
const UPLOADS = z.array(datasetUploadSchema);
const DATASETS_FAILED = "Unable to load datasets. Check your connection and try again.";
const UPLOADS_FAILED = "Unable to load this dataset. Check your connection and try again.";

const newestFirst = (uploads: readonly DatasetUpload[]) =>
  [...uploads].sort((left, right) => right.created_at.localeCompare(left.created_at));

export function PipelinesTab() {
  const [url, setUrl] = useDataUrl();
  const datasets = useLoad("datasets", DATASETS, DATASETS_FAILED);
  const dataset = datasets.value?.find(item => item.id === url.dataset) ?? null;
  const uploads = useLoad(dataset ? `datasets/${encodeURIComponent(dataset.id)}/uploads` : null, UPLOADS, UPLOADS_FAILED);
  const [uploadId, setUploadId] = useState("");
  const ordered = newestFirst(uploads.value ?? []);
  const upload = ordered.find(item => item.id === uploadId) ?? ordered[0] ?? null;
  const pipelineRef = useRef(url.pipeline);
  pipelineRef.current = url.pipeline;
  const onSelection = useCallback((selection: PipelineSelection) => {
    const next = selection.pipelineId && selection.pipelineId !== "new" ? selection.pipelineId : "";
    if (next !== pipelineRef.current) setUrl({ pipeline: next || null }, { history: "replace" });
  }, [setUrl]);

  return (
    <section className="flex flex-col gap-4">
      <h2 className="text-lg font-semibold">Pipelines</h2>
      {datasets.status === "loading" && <p role="status" className="text-sm text-muted-foreground">Loading datasets…</p>}
      {datasets.status === "error" && <div role="alert" className="flex items-center gap-3 text-sm text-destructive">
        <p>{datasets.error}</p>
        <Button type="button" variant="outline" size="sm" onClick={datasets.reload}>Retry</Button>
      </div>}
      {datasets.status === "ready" && <div className="grid max-w-3xl grid-cols-2 gap-3">
        <DatasetPicker datasets={datasets.value ?? []} value={url.dataset}
          onChange={id => { setUploadId(""); setUrl({ dataset: id || null, pipeline: null }); }} />
        {dataset && ordered.length > 0 && <Field label="Upload">{id => (
          <select id={id} className={SELECT_CLASS} value={upload?.id ?? ""} onChange={event => setUploadId(event.target.value)}>
            {ordered.map(item => <option key={item.id} value={item.id}>
              {`${item.filename} · ${item.row_count} rows · ${whenText(item.created_at)}`}
            </option>)}
          </select>
        )}</Field>}
      </div>}
      {datasets.status === "ready" && !dataset && <p className="text-sm text-muted-foreground">
        Choose a dataset with an uploaded file. The editor checks each step against that file's fields.
      </p>}
      {dataset && uploads.status === "loading" && <p role="status" className="text-sm text-muted-foreground">Loading uploads…</p>}
      {dataset && uploads.status === "error" && <div role="alert" className="flex items-center gap-3 text-sm text-destructive">
        <p>{uploads.error}</p>
        <Button type="button" variant="outline" size="sm" onClick={uploads.reload}>Retry</Button>
      </div>}
      {dataset && uploads.status === "ready" && !upload && <div className="flex flex-col gap-2 text-sm">
        <p>Upload a source file to this dataset first.</p>
        <Link className="text-primary underline-offset-4 hover:underline" to={dataHref({ tab: "datasets", dataset: dataset.id })}>
          Open the Datasets tab
        </Link>
      </div>}
      {dataset && upload && <PipelineEditor key={`${dataset.id}${upload.id}`} fields={upload.fields} busy={false}
        datasetId={dataset.id} datasetKind={dataset.kind} initialPipelineId={url.pipeline || undefined}
        onSelection={onSelection} />}
    </section>
  );
}
