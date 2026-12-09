import type { SummaryRun } from "./summaryContracts";

const DETAILS = "rounded-md border border-border p-3";
const SUMMARY = "cursor-pointer font-medium";

export function SummaryQualityReport({ run }: { readonly run: SummaryRun }) {
  const report = run.input_quality_report;
  return (
    <details className={`${DETAILS} text-sm`}>
      <summary className={SUMMARY}>Historical source quality · {report ? `policy v${report.policy_version}` : "not evaluated"}</summary>
      <div className="mt-2 flex flex-col gap-2">
        <p className="text-muted-foreground">This is the quality report retained with the approved input revision. It does not
          apply today's active policy retrospectively.</p>
        {!report && <p>No historical quality report. This does not mean quality checks passed.</p>}
        {report && <>
          <p>Evaluator {report.evaluator_version} · digest <code className="font-mono text-xs break-all">{report.digest}</code></p>
          {report.results.map(result => (
            <details key={result.check_id} className={DETAILS}>
              <summary className={SUMMARY}>{result.name} · {result.severity} · {result.status.replaceAll("_", " ")}</summary>
              <div className="mt-2 flex flex-col gap-1">
                <p>{result.message}</p>
                <p>Expected: <code className="font-mono text-xs">{JSON.stringify(result.expected)}</code></p>
                <p>Observed: <code className="font-mono text-xs">{JSON.stringify(result.observed)}</code></p>
                {!!result.affected_rows.length && (
                  <ul className="flex flex-col gap-1">
                    {result.affected_rows.map(row => (
                      <li key={`${row.row_number}-${row.locator}`}>
                        Row {row.row_number} · {row.locator} · source ID {row.source_id ?? "Not recorded"}
                        {row.present !== null && <> · {row.present ? `Value ${JSON.stringify(row.value)}` : "Value not recorded"}</>}
                      </li>
                    ))}
                  </ul>
                )}
                {run.input_acknowledged_warning_ids.includes(result.check_id)
                  && <p>Warning acknowledged when this source revision was approved.</p>}
              </div>
            </details>
          ))}
        </>}
      </div>
    </details>
  );
}
