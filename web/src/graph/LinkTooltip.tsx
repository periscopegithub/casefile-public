import { Unlink, X } from "lucide-react";
import { Button } from "../ui/button";
import type { GraphLink } from "./graphModel";

const DASH = "—";

export function LinkTooltip({ link, sourceLabel, sourceName, targetName, x, y, pinned, onPropose, onClose }: {
  readonly link: GraphLink; readonly sourceLabel: string | null; readonly sourceName: string;
  readonly targetName: string; readonly x: number; readonly y: number; readonly pinned: boolean;
  readonly onPropose?: () => void; readonly onClose?: () => void;
}) {
  const lines = (
    <>
      <p>Source: {sourceLabel ?? DASH}</p>
      <p>Date: {link.sourceDate ?? DASH}</p>
      <p>Security: {link.securityLevel ?? DASH}</p>
      <p>Reference: {link.reference ?? DASH}</p>
    </>
  );
  if (!pinned) {
    return (
      <div className="pointer-events-none fixed z-40" style={{ left: x + 12, top: y - 8 }} role="tooltip">
        <div className="min-w-[180px] rounded-md border border-border bg-card p-2 text-xs shadow-md">
          <p className="mb-1 font-semibold">{link.label}</p>
          <p className="mb-1 text-muted-foreground">{sourceName} → {targetName}</p>
          {lines}
        </div>
      </div>
    );
  }
  return (
    <div className="fixed z-40" style={{ left: x + 12, top: y - 8 }} role="dialog"
      aria-label={`Link details: ${link.label}`}>
      <div className="min-w-[180px] rounded-md border border-border bg-card p-2 text-xs shadow-md">
        <div className="mb-1 flex items-start justify-between gap-2">
          <p className="font-semibold">{link.label}</p>
          <button type="button" aria-label="Close link details" title="Close link details"
            className="text-muted-foreground transition-colors hover:text-foreground" onClick={onClose}>
            <X className="size-3.5" />
          </button>
        </div>
        <p className="mb-1 text-muted-foreground">{sourceName} → {targetName}</p>
        {lines}
        <Button variant="outline" size="sm" className="mt-2" onClick={onPropose}>
          <Unlink />
          Propose retiring this link
        </Button>
      </div>
    </div>
  );
}
