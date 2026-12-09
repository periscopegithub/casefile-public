import type { ReferenceManifest } from "./joinContracts";

const ORIGINAL = "None · original rows";

export function JoinReferenceDetails({ reference }: { readonly reference: ReferenceManifest }) {
  const rows: readonly (readonly [string, string, boolean])[] = [
    ["Reference dataset", reference.dataset_id, false],
    ["Approved reference revision", reference.revision_id, false],
    ["Reference source SHA-256", reference.source_sha256, true],
    ["Reference snapshot SHA-256", reference.snapshot_sha256, true],
    ["Reference mapping version", String(reference.mapping_version), false],
    ["Reference pipeline", reference.pipeline_id ? `${reference.pipeline_id} · v${reference.pipeline_version}` : ORIGINAL, false],
    ["Reference engine", reference.engine_version ?? ORIGINAL, false],
    ["Reference output SHA-256", reference.output_sha256 ?? ORIGINAL, true],
  ];
  return (
    <details className="rounded-md border border-border bg-card p-3 text-sm">
      <summary className="cursor-pointer font-medium">Pinned reference and review bindings</summary>
      <dl className="mt-2 grid grid-cols-[220px_1fr] gap-x-4 gap-y-1.5">
        {rows.map(([term, value, code]) => (
          <div key={term} className="contents">
            <dt className="text-muted-foreground">{term}</dt>
            <dd className="min-w-0 break-all">{code ? <code className="font-mono text-xs">{value}</code> : value}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}
