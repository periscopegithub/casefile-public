import { Button } from "../ui/button";

export function MutationStatus({ busy, error, uncertain, retry }: {
  readonly busy: boolean; readonly error: string; readonly uncertain: boolean; readonly retry: () => void;
}) {
  return <>
    {busy && <p role="status" className="text-sm text-muted-foreground">Saving request…</p>}
    {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    {uncertain && (
      <div role="status" className="flex flex-col gap-2 rounded-md border border-border bg-muted/30 p-3 text-sm">
        <p>The request outcome is uncertain. Its exact selections and request ID are retained.</p>
        <div><Button type="button" variant="outline" size="sm" disabled={busy} onClick={retry}>Retry exact request</Button></div>
      </div>
    )}
  </>;
}
