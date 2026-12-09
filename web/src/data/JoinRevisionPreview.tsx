import { Button } from "../ui/button";
import type { JoinRun } from "./joinContracts";

const DETAILS = "rounded-md border border-border p-3";
const SUMMARY = "cursor-pointer font-medium";

export function JoinRevisionPreview({ join, busy = false, primaryLocators = {}, onPrimaryDownload = null, onReferenceDownload = null }: {
  readonly join: JoinRun; readonly busy?: boolean;
  readonly primaryLocators?: Readonly<Record<number, string>>;
  readonly onPrimaryDownload?: (() => void) | null; readonly onReferenceDownload?: (() => void) | null;
}) {
  const counts: readonly (readonly [string, number])[] = [
    ["Matched rows", join.matched_rows.length],
    ["Unmatched rows", join.unmatched_rows.length],
    ["Excluded by join", join.mode === "inner" ? join.unmatched_rows.length : 0],
  ];
  return (
    <section aria-label="Join match review" className="flex flex-col gap-3 rounded-md border border-border bg-card p-4 text-sm">
      <h4 className="font-semibold">Reference matches · step {join.step_index + 1}</h4>
      <p>Exact raw key: <code className="font-mono text-xs">{join.field}</code> · {join.mode} join</p>
      <dl className="grid grid-cols-[180px_1fr] gap-x-4 gap-y-1">
        {counts.map(([term, value]) => (
          <div key={term} className="contents">
            <dt className="text-muted-foreground">{term}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      <details className={DETAILS}>
        <summary className={SUMMARY}>Matched source rows ({join.matches.length})</summary>
        {!join.matches.length && <p className="mt-2 text-muted-foreground">No rows matched this reference revision.</p>}
        <ul className="mt-2 flex flex-col gap-3">
          {join.matches.map(match => (
            <li key={match.primary_row} className="flex flex-col gap-1">
              <p>Primary row {match.primary_row} → reference ID <code className="font-mono text-xs">{match.reference_source_id}</code></p>
              <p className="text-muted-foreground">Primary locator: {primaryLocators[match.primary_row]
                ?? "Outside the available sample; inspect the original file."}</p>
              <p className="text-muted-foreground">Reference row {match.reference_row} · {match.reference_locator} · revision {join.reference.revision_id}</p>
              <div className="flex gap-2">
                <Button type="button" variant="outline" size="sm" disabled={busy || !onPrimaryDownload}
                  aria-label={`Download primary source for row ${match.primary_row}`}
                  onClick={() => onPrimaryDownload?.()}>Download primary source</Button>
                <Button type="button" variant="outline" size="sm" disabled={busy || !onReferenceDownload}
                  aria-label={`Download reference source for primary row ${match.primary_row}`}
                  onClick={() => onReferenceDownload?.()}>Download reference source</Button>
              </div>
            </li>
          ))}
        </ul>
        {!!join.matches.length && <p className="mt-2 text-muted-foreground">Downloads contain the complete original files. Use
          the row numbers and locators above to inspect each match.</p>}
      </details>
      <details className={DETAILS}>
        <summary className={SUMMARY}>Unmatched original rows ({join.unmatched_rows.length})</summary>
        <p className="mt-2">{join.unmatched_rows.join(", ") || "None"}</p>
        <p className="text-muted-foreground">These keys are missing, null, empty, or have no exact source ID in the pinned
          reference snapshot. Check the original key and reference revision; whitespace and capital letters are significant.</p>
        <p className="text-muted-foreground">{join.mode === "left"
          ? "These rows are retained with missing reference output fields."
          : "These rows are excluded from this output. Records already in the graph and earlier evidence are kept."}</p>
      </details>
      <details className={DETAILS}>
        <summary className={SUMMARY}>Joined output fields</summary>
        <ul className="mt-2 flex flex-col gap-1">
          {Object.entries(join.outputs).map(([field, output]) => (
            <li key={field}><code className="font-mono text-xs">{field}</code> → <code className="font-mono text-xs">{output}</code></li>
          ))}
        </ul>
      </details>
      <details className={DETAILS}>
        <summary className={SUMMARY}>Reference contributions to derived fields</summary>
        <ul className="mt-2 flex flex-col gap-1">
          {Object.entries(join.derived_fields).map(([output, fields]) => (
            <li key={output}><code className="font-mono text-xs">{output}</code> from reference {fields.join(", ")}</li>
          ))}
        </ul>
      </details>
    </section>
  );
}
