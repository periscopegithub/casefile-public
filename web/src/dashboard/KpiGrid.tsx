import { Circle, Inbox, Link2 } from "lucide-react";
import type { Presentation } from "../api/contracts";
import { href } from "../router/routes";
import { typeIcon } from "../shell/typeIcons";
import type { Kpis } from "./dashboardContracts";
import { KpiCard } from "./KpiCard";

const FALLBACK_COLOR = "#6b7280";

export function KpiGrid({ kpis, presentation }: { readonly kpis: Kpis; readonly presentation: Presentation | null }) {
  return (
    <section aria-label="Overview" className="grid grid-cols-3 gap-6">
      {kpis.types.map(type => {
        const types = presentation?.object_types;
        const shown = types && Object.hasOwn(types, type.type_id) ? types[type.type_id] : undefined;
        return (
          <KpiCard key={type.type_id} kind={type.type_id} label={type.label} count={type.count}
            icon={shown ? typeIcon(shown.icon) : Circle} color={shown?.color ?? FALLBACK_COLOR}
            href={href("entities", { type: type.type_id })} />
        );
      })}
      <KpiCard kind="links" label="Links" count={kpis.links} icon={Link2} color="#3b82f6" href={href("graph")} />
      <KpiCard kind="awaiting" label="Awaiting my approval" count={kpis.awaiting_my_approval} icon={Inbox}
        color="#f59e0b" href={href("review", { tab: "awaiting" })} />
    </section>
  );
}
