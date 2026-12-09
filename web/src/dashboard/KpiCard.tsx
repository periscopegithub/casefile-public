import type { LucideIcon } from "lucide-react";
import { Link } from "react-router";

export function KpiCard({ kind, label, count, icon: Icon, color, href }: {
  readonly kind: string;
  readonly label: string;
  readonly count: number;
  readonly icon: LucideIcon;
  readonly color: string;
  readonly href: string;
}) {
  return (
    <Link to={href} aria-label={`${count} ${label}`} data-kpi={kind}
      className="flex items-center gap-4 rounded-lg border border-border bg-card p-6 text-card-foreground transition-colors hover:bg-muted/50 focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none">
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-md" style={{ backgroundColor: `${color}1a` }}>
        <Icon className="size-5" style={{ color }} aria-hidden="true" />
      </span>
      <span className="flex min-w-0 flex-col">
        <span className="text-[28px] leading-[1.2] font-semibold">{count}</span>
        <span className="truncate text-xs tracking-wide text-muted-foreground uppercase">{label}</span>
      </span>
    </Link>
  );
}
