import { filenameFrom, saveBlob } from "../dashboard/download";
import type { PipelineVersion } from "../data/pipelineContracts";
import { useDataRequest } from "../data/useDataRequest";
import { ValueText } from "../data/ValueText";
import { Button } from "../ui/button";
import { summarySourcePath } from "./summaryApi";
import type { SummaryCitation, SummarySourceRow } from "./summaryContracts";

const DETAILS = "rounded-md border border-border p-3";
const SUMMARY = "cursor-pointer font-medium";

export function SourceCitation({ source, busy, onDownload }: {
  readonly source: SummaryCitation; readonly busy: boolean; readonly onDownload: (source: SummaryCitation) => void;
}) {
  return (
    <div className="flex flex-col gap-1">
      <p>Dataset {source.dataset_id} · revision {source.revision_id} · upload {source.upload_id}</p>
      <p>Row {source.row_number} · {source.locator}</p>
      <p>Source SHA-256: <code className="font-mono text-xs break-all">{source.source_sha256}</code></p>
      <h4 className="font-semibold">Exact original source excerpt</h4>
      <pre className="m-0 max-w-full whitespace-pre-wrap break-words rounded-md bg-muted/30 p-2 font-mono text-xs">{source.quote}</pre>
      <p className="text-muted-foreground">The excerpt is bounded; download the original upload for the full source.</p>
      <div>
        <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => onDownload(source)}>
          {`Download original upload · ${source.dataset_id} · row ${source.row_number}`}
        </Button>
      </div>
    </div>
  );
}

function TransformationChain({ pipeline }: { readonly pipeline: PipelineVersion | null }) {
  return pipeline ? (
    <details className={DETAILS}>
      <summary className={SUMMARY}>Transformation recipe {pipeline.pipeline_id} · v{pipeline.version} · engine {pipeline.engine_version}</summary>
      <ol className="mt-2 flex list-decimal flex-col gap-1 pl-5">
        {pipeline.steps.map((step, index) => <li key={index}><ValueText value={step} /></li>)}
      </ol>
    </details>
  ) : <p className="text-muted-foreground">No transformation recipe · original input fields.</p>;
}

export function SummarySourceDetails({ row, busy, onDownload }: {
  readonly row: SummarySourceRow; readonly busy: boolean; readonly onDownload: (source: SummaryCitation) => void;
}) {
  return (
    <details open className={DETAILS}>
      <summary className={SUMMARY}>Source {row.source_id} · row {row.row_number} · {row.locator}</summary>
      <div className="mt-2 flex flex-col gap-3">
        <p>Record {row.record_id}</p>
        <SourceCitation source={row.source} busy={busy} onDownload={onDownload} />
        <div className="grid grid-cols-2 gap-3">
          <div className="flex flex-col gap-1">
            <h4 className="font-semibold">Mapped properties used in the calculation</h4>
            <ValueText value={row.values} />
          </div>
          <div className="flex flex-col gap-1">
            <h4 className="font-semibold">Original raw row values</h4>
            <ValueText value={row.raw_values} />
          </div>
        </div>
        <details className={DETAILS}>
          <summary className={SUMMARY}>Mapped properties → input fields</summary>
          <dl className="mt-2 grid grid-cols-[220px_1fr] gap-x-4 gap-y-1">
            {Object.entries(row.property_fields).map(([property, field]) => (
              <div key={property} className="contents">
                <dt className="text-muted-foreground">{property}</dt>
                <dd className="min-w-0 break-all">{field}</dd>
              </div>
            ))}
          </dl>
          <p className="mt-2 text-muted-foreground">When an input field is derived, follow the ordered transformation steps below
            to its raw fields and joined source.</p>
        </details>
        <TransformationChain pipeline={row.pipeline} />
        {row.reference_source && (
          <details className={DETAILS}>
            <summary className={SUMMARY}>Joined reference source</summary>
            <div className="mt-2 flex flex-col gap-2">
              <SourceCitation source={row.reference_source} busy={busy} onDownload={onDownload} />
              <h4 className="font-semibold">Reference values</h4>
              <ValueText value={row.reference_values} />
              <h4 className="font-semibold">Reference property → field mapping</h4>
              <ValueText value={row.reference_property_fields} />
              <TransformationChain pipeline={row.reference_pipeline} />
            </div>
          </details>
        )}
      </div>
    </details>
  );
}

export function SummarySources({ rows, sourceIds }: {
  readonly rows: readonly SummarySourceRow[]; readonly sourceIds: readonly string[];
}) {
  const { run, busy, error } = useDataRequest();
  const ids = new Set(sourceIds);
  const selected = rows.filter(row => ids.has(row.source_id));
  const download = (source: SummaryCitation) => void run(async client => {
    const result = await client.download(summarySourcePath(source));
    if (result) saveBlob(result.blob, filenameFrom(result.disposition, `${source.upload_id}-original`));
  });
  return (
    <section aria-label="Summary contributing source rows" className="flex flex-col gap-3 text-sm">
      <h4 className="font-semibold">Contributing source rows ({selected.length})</h4>
      {!selected.length && <p className="text-muted-foreground">No contributing rows for this selection.</p>}
      {selected.length !== ids.size && <p role="alert" className="text-destructive">Some contributing source rows are
        unavailable. This is incomplete lineage.</p>}
      {error && <p role="alert" className="text-destructive">{error}</p>}
      {selected.map(row => <SummarySourceDetails key={row.source_id} row={row} busy={busy} onDownload={download} />)}
    </section>
  );
}
