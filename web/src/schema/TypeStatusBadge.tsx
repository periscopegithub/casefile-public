import { cn } from "../lib/utils";
import { STATUS_LABELS } from "../typeContracts";
import type { TypeStatus } from "../typeContracts";
import { Badge } from "../ui/badge";

const TONES: Readonly<Record<TypeStatus, string>> = {
  experimental: "border-amber-500/40 text-amber-300",
  active: "border-emerald-500/40 text-emerald-300",
  deprecated: "border-border text-muted-foreground",
};

export function TypeStatusBadge({ status }: { readonly status: TypeStatus }) {
  return <Badge variant="outline" className={cn(TONES[status])}>{STATUS_LABELS[status]}</Badge>;
}
