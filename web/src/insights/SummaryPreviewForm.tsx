import { useId, useState } from "react";
import type { DatasetRevision } from "../data/datasetContracts";
import { whenText } from "../data/dataFormat";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { Button } from "../ui/button";
import { Label } from "../ui/label";
import { MutationStatus } from "./MutationStatus";
import { summaryRunSchema } from "./summaryContracts";
import type { SummaryRun, SummaryVersion } from "./summaryContracts";
import { useInsightsMutation } from "./useInsightsMutation";

export function SummaryPreviewForm({ path, version, revisions, currentVersion, prepared, onQueued }: {
  readonly path: string; readonly version: SummaryVersion; readonly revisions: readonly DatasetRevision[];
  readonly currentVersion: number | null; readonly prepared: SummaryRun | null; readonly onQueued: (run: SummaryRun) => void;
}) {
  const id = useId();
  const [revisionId, setRevisionId] = useState(prepared?.input_revision_id ?? "");
  const mutation = useInsightsMutation(summaryRunSchema, onQueued);
  const approved = revisions.filter(item => item.status === "approved" && item.dataset_id === version.dataset_id);
  const selected = approved.find(item => item.id === revisionId);
  const latest = approved.reduce<DatasetRevision | null>((found, item) => !found || item.number > found.number ? item : found, null);
  return (
    <section aria-label="Summary preview inputs" className="flex flex-col gap-3 rounded-md border border-border p-4 text-sm">
      <h4 className="font-semibold">Preview definition v{version.version}</h4>
      {prepared && <p role="status" className="rounded-md border border-border bg-muted/30 p-3">Prepared from run {prepared.id}.
        Definition v{prepared.definition_version} and input revision {prepared.input_revision_id} stay pinned until you
        explicitly change a selection.</p>}
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`${id}-revision`}>Approved input revision</Label>
        <select id={`${id}-revision`} className={SELECT_CLASS} value={revisionId} disabled={mutation.locked}
          onChange={event => setRevisionId(event.target.value)}>
          <option value="">Select an approved revision explicitly</option>
          {approved.map(item => (
            <option key={item.id} value={item.id}>{`Revision ${item.number} · ${whenText(item.created_at)} · ${item.id}`}</option>
          ))}
        </select>
      </div>
      {!approved.length && <p className="text-muted-foreground">No approved input revisions are available for this dataset.</p>}
      {selected && <>
        <p>Input source SHA-256: <code className="font-mono text-xs break-all">{selected.source_sha256}</code></p>
        <p>Mapping v{selected.mapping_version} · pipeline {selected.pipeline
          ? `${selected.pipeline.pipeline_id} v${selected.pipeline.version}` : "none"}</p>
      </>}
      {selected && latest && latest.number > selected.number && <p role="status" className="text-muted-foreground">Newer
        approved revision {latest.number} is available. This preview retains revision {selected.number}; use the selector to
        change it.</p>}
      <p className="text-muted-foreground">Previews run as persistent jobs. Publication needs an eligible approver and adds no
        graph entities or assertions.</p>
      {currentVersion === null && <p role="status" className="text-muted-foreground">Loading the workspace version…</p>}
      <div>
        <Button type="button" disabled={!selected || mutation.locked || currentVersion === null} onClick={() => {
          if (selected && currentVersion !== null) {
            mutation.submit({ path: `${path}/runs`, payload: { definition_version: version.version,
              input_revision_id: selected.id, expected_version: currentVersion } });
          }
        }}>Queue summary preview</Button>
      </div>
      <MutationStatus {...mutation} />
    </section>
  );
}
