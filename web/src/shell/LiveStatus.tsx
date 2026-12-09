import type { LiveMode } from "../api/useChanges";
import { Badge } from "../ui/badge";

export function LiveStatus({ mode, error }: { readonly mode: LiveMode; readonly error: string }) {
  if (mode === "paused")
    return error ? <small role="status" className="text-xs text-muted-foreground">{`Live updates stopped: ${error}`}</small> : null;
  return (
    <Badge role="status" variant={mode === "live" ? "secondary" : "outline"}>
      {mode === "live" ? "Live" : "Updating every 5 s"}
    </Badge>
  );
}
