import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { Button } from "../ui/button";

export function SelectionPill({ count, position, onFindPath, pathLoading, onCompare, onProposeLink }: {
  readonly count: number; readonly position: { x: number; y: number }; readonly onFindPath: () => void;
  readonly pathLoading: boolean; readonly onCompare: () => void; readonly onProposeLink: () => void;
}) {
  const [shift, setShift] = useState(false);
  useEffect(() => {
    const track = (event: KeyboardEvent) => setShift(event.shiftKey);
    document.addEventListener("keydown", track);
    document.addEventListener("keyup", track);
    return () => {
      document.removeEventListener("keydown", track);
      document.removeEventListener("keyup", track);
    };
  }, []);
  if (count < 2) return null;
  const pair = count === 2;
  return (
    <div className={`absolute z-30 flex w-max items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 shadow-lg ${shift ? "pointer-events-none" : ""}`}
      style={{ left: position.x, top: position.y, transform: "translate(-50%, -120%)" }}>
      <span className="whitespace-nowrap text-xs font-semibold text-muted-foreground">{count} selected</span>
      {pair && (
        <Button size="sm" disabled={pathLoading} onClick={onFindPath}
          aria-label={pathLoading ? "Searching for shortest path between 2 selected graph nodes"
            : "Find shortest path between 2 selected graph nodes"}>
          {pathLoading ? <><Loader2 className="mr-1 h-3 w-3 animate-spin" />Searching…</> : "Find shortest path"}
        </Button>
      )}
      <Button size="sm" onClick={onCompare} aria-label={`Compare ${count} selected graph nodes side by side`}>
        Compare
      </Button>
      {pair && (
        <Button size="sm" variant="outline" onClick={onProposeLink}
          aria-label="Propose a link between the 2 selected graph nodes">
          Propose link…
        </Button>
      )}
    </div>
  );
}
