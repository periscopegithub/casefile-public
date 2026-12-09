import { z } from "zod";
import { Button } from "../ui/button";
import { datasetSchema } from "./datasetContracts";
import { DatasetPicker } from "./DatasetPicker";
import { useDataUrl } from "./dataUrl";
import { QualityPolicyEditor } from "./QualityPolicyEditor";
import type { CurrentVersion } from "./useCurrentVersion";
import { useLoad } from "./useLoad";

const DATASETS = z.array(datasetSchema);
const DATASETS_FAILED = "Unable to load datasets. Check your connection and try again.";

export function QualityTab({ current }: { readonly current: CurrentVersion }) {
  const [url, setUrl] = useDataUrl();
  const datasets = useLoad("datasets", DATASETS, DATASETS_FAILED);
  const dataset = datasets.value?.find(item => item.id === url.dataset) ?? null;
  return (
    <section className="flex flex-col gap-4">
      <h2 className="text-lg font-semibold">Quality</h2>
      {datasets.status === "loading" && <p role="status" className="text-sm text-muted-foreground">Loading datasets…</p>}
      {datasets.status === "error" && <div role="alert" className="flex items-center gap-3 text-sm text-destructive">
        <p>{datasets.error}</p>
        <Button type="button" variant="outline" size="sm" onClick={datasets.reload}>Retry</Button>
      </div>}
      {datasets.status === "ready" && <div className="max-w-md">
        <DatasetPicker datasets={datasets.value ?? []} value={url.dataset}
          onChange={id => setUrl({ dataset: id || null, revision: null })} />
      </div>}
      {datasets.status === "ready" && !dataset && <p className="text-sm text-muted-foreground">
        Choose a dataset to see and edit its quality policy.
      </p>}
      {dataset && <QualityPolicyEditor key={dataset.id} datasetId={dataset.id} current={current} />}
    </section>
  );
}
