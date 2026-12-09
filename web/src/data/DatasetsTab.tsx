import { useMemo, useState } from "react";
import { toast } from "sonner";
import { z } from "zod";
import { Button } from "../ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "../ui/dialog";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ui/table";
import { REVISION_STATUS } from "./dataFormat";
import { DatasetCreateForm } from "./DatasetCreateForm";
import { datasetSchema, datasetTypesSchema } from "./datasetContracts";
import type { CreateDataset, Dataset, DatasetTypes } from "./datasetContracts";
import { DatasetDetail } from "./DatasetDetail";
import { useDataUrl } from "./dataUrl";
import { datasetOperationSchema } from "./operationsContracts";
import type { DatasetOperation } from "./operationsContracts";
import { activeQualityLabel, latestQualitySummary } from "./operationsSummary";
import type { CurrentVersion } from "./useCurrentVersion";
import { useDataRequest } from "./useDataRequest";
import { useLoad } from "./useLoad";

const LOAD_FAILED = "Unable to load datasets. Check your connection and try again.";
const operationsSchema = z.array(datasetOperationSchema);

function typeText(dataset: Dataset, types: DatasetTypes | null): string {
  const entries = dataset.kind === "object" ? types?.object_types : types?.link_types;
  const label = entries?.find(entry => entry.id === dataset.type_id)?.label ?? dataset.type_id;
  return `${dataset.kind === "object" ? "Objects" : "Relationships"} · ${label} · v${dataset.type_version}`;
}

function DatasetRows({ operations, types, selected, onOpen }: {
  readonly operations: readonly DatasetOperation[]; readonly types: DatasetTypes | null; readonly selected: string;
  readonly onOpen: (id: string) => void;
}) {
  return (
    <Table aria-label="Datasets">
      <TableHeader>
        <TableRow>
          {["Name", "Type", "Latest published", "Latest run", "Quality", "Active policy"].map(name => (
            <TableHead key={name} className="text-muted-foreground">{name}</TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {operations.map(({ dataset, latest_published: published, latest_run: latest, active_quality_version: policy }) => (
          <TableRow key={dataset.id} data-dataset-id={dataset.id} aria-selected={dataset.id === selected}
            className="aria-selected:bg-muted">
            <TableCell>
              <button type="button" aria-label={`Open dataset ${dataset.name}`}
                className="font-medium text-primary underline-offset-4 hover:underline" onClick={() => onOpen(dataset.id)}>
                {dataset.name}
              </button>
            </TableCell>
            <TableCell>{typeText(dataset, types)}</TableCell>
            <TableCell>{published ? `Revision ${published.number}` : "None"}</TableCell>
            <TableCell>{latest ? `Revision ${latest.number} · ${REVISION_STATUS[latest.status]}` : "None"}</TableCell>
            <TableCell>{latestQualitySummary(latest)}</TableCell>
            <TableCell>{activeQualityLabel(policy)}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

export function DatasetsTab({ current }: { readonly current: CurrentVersion }) {
  const [url, setUrl] = useDataUrl();
  const operations = useLoad("operations", operationsSchema, LOAD_FAILED);
  const types = useLoad("types", datasetTypesSchema, LOAD_FAILED);
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<Dataset | null>(null);
  const { run, busy, error } = useDataRequest();
  const list = useMemo(() => operations.value ?? [], [operations.value]);
  const endpoints = useMemo(() => list
    .filter(item => item.dataset.kind === "object" && item.latest_published !== null).map(item => item.dataset), [list]);
  const operation = list.find(item => item.dataset.id === url.dataset) ?? null;
  const dataset = operation?.dataset ?? (created?.id === url.dataset ? created : null);
  const reloadOperations = operations.reload;

  const create = (payload: CreateDataset) => {
    void run(async client => {
      const next = await client.post("datasets", payload, datasetSchema);
      if (!next) return;
      setCreated(next);
      setCreating(false);
      toast.success("Dataset created");
      setUrl({ dataset: next.id, revision: null });
      reloadOperations();
    });
  };

  const loadError = operations.error || types.error;
  const loaded = operations.status === "ready" && types.status === "ready";
  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between gap-4">
        <h2 className="text-lg font-semibold">Datasets</h2>
        <div className="flex gap-2">
          <Button type="button" variant="outline" onClick={() => { operations.reload(); types.reload(); }}>Refresh datasets</Button>
          <Button type="button" disabled={types.value === null} onClick={() => setCreating(true)}>New dataset</Button>
        </div>
      </div>
      <Dialog open={creating} onOpenChange={setCreating}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>New dataset</DialogTitle>
          </DialogHeader>
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          {types.value && <DatasetCreateForm types={types.value} busy={busy} onCreate={create} />}
        </DialogContent>
      </Dialog>
      {(operations.status === "loading" || types.status === "loading") && !loadError
        && <p role="status" className="text-sm text-muted-foreground">Loading datasets…</p>}
      {loadError && (
        <div role="alert" className="flex items-center gap-3 text-sm text-destructive">
          <p>{loadError}</p>
          <Button type="button" variant="outline" size="sm" onClick={() => { operations.reload(); types.reload(); }}>Retry</Button>
        </div>
      )}
      {operations.status === "ready" && !list.length && <p className="text-sm text-muted-foreground">No datasets yet. Create one
        to upload a source file.</p>}
      {!!list.length && <DatasetRows operations={list} types={types.value} selected={url.dataset}
        onOpen={id => setUrl({ dataset: id, revision: null })} />}
      {url.dataset && loaded && !dataset && <p role="status" className="text-sm">There is no dataset with this ID.</p>}
      {dataset && types.value && (
        <DatasetDetail key={dataset.id} dataset={dataset} operation={operation} types={types.value} endpoints={endpoints}
          current={current} inspect={url.revision} onChanged={reloadOperations}
          onInspect={(datasetId, revisionId) => setUrl({ dataset: datasetId, revision: revisionId })} />
      )}
    </div>
  );
}
