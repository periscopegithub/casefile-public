import type { DatasetRevision, DatasetUpload } from "./datasetContracts";
import type { ReferenceManifest } from "./joinContracts";
import { JoinRevisionPreview } from "./JoinRevisionPreview";
import { ValueText } from "./ValueText";

const DETAILS = "rounded-md border border-border p-3";
const SUMMARY = "cursor-pointer font-medium";

export function PipelineRevisionPreview({ revision, source, busy = false, onDownload = null, onReferenceDownload = null }: {
  readonly revision: DatasetRevision; readonly source: DatasetUpload | null;
  readonly busy?: boolean; readonly onDownload?: (() => void) | null;
  readonly onReferenceDownload?: ((reference: ReferenceManifest) => void) | null;
}) {
  const run = revision.pipeline_run;
  if (!revision.pipeline) return null;
  const sourceRows = source?.sample_rows ?? [];
  const numbers = [...new Set([...sourceRows.map(row => row.number), ...revision.transformed_sample_rows.map(row => row.number)])]
    .sort((a, b) => a - b);
  const join = run?.join ?? null;
  return (
    <section aria-label="Transformation preview" className="flex flex-col gap-3 rounded-md border border-border bg-card p-4 text-sm">
      <h4 className="font-semibold">Transformation result</h4>
      <p className="text-muted-foreground">Generated values are transformation-derived. They are not raw quotations or verified findings.</p>
      {run ? <>
        <p>Whole-file run: {run.input_rows} input rows → {run.output_rows} output rows · {run.excluded_rows.length} excluded rows</p>
        {join && <JoinRevisionPreview join={join} busy={busy} onPrimaryDownload={onDownload}
          primaryLocators={Object.fromEntries([...sourceRows, ...revision.transformed_sample_rows].map(row => [row.number, row.locator]))}
          onReferenceDownload={onReferenceDownload ? () => onReferenceDownload(join.reference) : null} />}
        <details className={DETAILS}>
          <summary className={SUMMARY}>Step counts and excluded original rows</summary>
          <ol className="mt-2 flex flex-col gap-1">
            {run.steps.map(step => (
              <li key={step.index}>
                Step {step.index + 1} · {step.op}: {step.input_rows} input → {step.output_rows} output · {step.changed_rows} changed
                {!!step.excluded_rows.length && <p className="text-muted-foreground">Excluded original rows: {step.excluded_rows.join(", ")}</p>}
              </li>
            ))}
          </ol>
          <p className="mt-2">All excluded original rows: {run.excluded_rows.join(", ") || "None"}</p>
        </details>
        <details className={DETAILS}>
          <summary className={SUMMARY}>Output field derivations</summary>
          <ul className="mt-2 flex flex-col gap-1">
            {run.derivations.map(item => (
              <li key={item.field}>
                <code className="font-mono text-xs">{item.field}</code> from {item.input_fields.join(", ")} · steps{" "}
                {item.step_indices.map(index => index + 1).join(", ")}
              </li>
            ))}
          </ul>
        </details>
      </> : <p className="text-muted-foreground">Transformation run details are not yet available.</p>}
      <details className={DETAILS}>
        <summary className={SUMMARY}>Before / after sample rows</summary>
        <p className="mt-2 text-muted-foreground">Samples are bounded; row numbers refer to the original source. Download the
          original source to inspect all raw rows.</p>
        {!numbers.length && <p className="mt-2 text-muted-foreground">No sample rows to show.</p>}
        {numbers.map(number => {
          const before = sourceRows.find(row => row.number === number);
          const after = revision.transformed_sample_rows.find(row => row.number === number);
          const excluded = run?.excluded_rows.includes(number) ?? false;
          return (
            <section key={number} className="mt-3 flex flex-col gap-2">
              <h4 className="font-medium">Original row {number}</h4>
              <div className="grid grid-cols-2 gap-3">
                <div className="flex flex-col gap-1">
                  <p className="text-muted-foreground">Before · raw source{before ? ` · ${before.locator}` : ""}</p>
                  {before ? <ValueText value={before.values} />
                    : <p>Outside the available raw sample. Download the source.</p>}
                </div>
                <div className="flex flex-col gap-1">
                  <p className="text-muted-foreground">After · generated values{after ? ` · ${after.locator}` : ""}</p>
                  {after ? <ValueText value={after.values} />
                    : <p>{excluded ? "Excluded by the pipeline; the original source is kept."
                      : "Outside the transformed sample or awaiting validation."}</p>}
                </div>
              </div>
            </section>
          );
        })}
      </details>
    </section>
  );
}
