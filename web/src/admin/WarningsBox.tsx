export function WarningsBox({ warnings }: { readonly warnings: readonly string[] }) {
  if (!warnings.length) return null;
  return (
    <section aria-label="Approval warnings" className="flex flex-col gap-2 rounded-xl border border-border bg-card p-4">
      <p className="text-sm font-medium">Approval warnings</p>
      <ul className="flex list-disc flex-col gap-1 pl-5 text-sm text-muted-foreground">
        {warnings.map(warning => <li key={warning}>{warning}</li>)}
      </ul>
    </section>
  );
}
