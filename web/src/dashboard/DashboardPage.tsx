import { usePresentation } from "../api/usePresentation";
import { useViewContext } from "../copilot/viewContext";
import { Button } from "../ui/button";
import { Skeleton } from "../ui/skeleton";
import { BriefButton } from "./BriefButton";
import { DASHBOARD_VIEW } from "./dashboardView";
import { KpiGrid } from "./KpiGrid";
import { RecentActivity } from "./RecentActivity";
import { useKpis } from "./useKpis";

const SKELETONS = [0, 1, 2, 3, 4, 5];

export function DashboardPage() {
  useViewContext(DASHBOARD_VIEW);
  const { presentation } = usePresentation();
  const { status, kpis, error, reload } = useKpis();
  return (
    <section className="flex flex-col gap-12">
      <div className="flex items-start justify-between gap-6">
        <h1 className="text-xl font-semibold">Dashboard</h1>
        <BriefButton />
      </div>
      {status === "loading" && (
        <div aria-busy="true" aria-label="Loading the overview" className="grid grid-cols-3 gap-6">
          {SKELETONS.map(item => <Skeleton key={item} className="h-[106px] rounded-lg" />)}
        </div>
      )}
      {status === "error" && (
        <div className="flex flex-col items-start gap-3">
          <p role="alert" className="text-sm text-destructive">{error}</p>
          <Button type="button" variant="outline" onClick={reload}>Retry</Button>
        </div>
      )}
      {status === "ready" && kpis && <KpiGrid kpis={kpis} presentation={presentation} />}
      <RecentActivity />
    </section>
  );
}
