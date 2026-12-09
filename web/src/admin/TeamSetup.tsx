import { useMemo, useState } from "react";
import { Link, useParams } from "react-router";
import { useViewContext } from "../copilot/viewContext";
import type { ViewSnapshot } from "../copilot/viewContextContract";
import { useLoad } from "../data/useLoad";
import type { Loaded } from "../data/useLoad";
import { href } from "../router/routes";
import { Button } from "../ui/button";
import { AccessCard } from "./AccessCard";
import { orgChartSchema, teamAccessViewSchema, warningsSchema } from "./adminContracts";
import type { TeamAccessView, TeamView } from "./adminContracts";
import { adminPaths } from "./adminRequests";
import {
  ACCESS_CHANGED, LOADING_TEAM, ORG_LOAD_FAILED, REMOVED_TEAM_LOCKED, TEAM_CHANGED, TEAM_LOAD_FAILED, teamIdLine,
  teamSetupTitle,
} from "./adminText";
import { conflictToast } from "./adminToasts";
import { FunctionForm } from "./FunctionForm";
import { WarningsBox } from "./WarningsBox";

function LoadFailure({ load }: { readonly load: Loaded<unknown> }) {
  if (load.status !== "error") return null;
  return (
    <div className="flex items-center gap-3">
      <p role="alert" className="text-sm text-destructive">{load.error}</p>
      <Button type="button" variant="outline" size="sm" onClick={load.reload}>Retry</Button>
    </div>
  );
}

export function TeamSetup() {
  const { teamId = "" } = useParams();
  return <TeamSetupBody key={teamId} teamId={teamId} />;
}

function TeamSetupBody({ teamId }: { readonly teamId: string }) {
  const access = useLoad(adminPaths.access(teamId), teamAccessViewSchema, TEAM_LOAD_FAILED);
  const warnings = useLoad(adminPaths.warnings(teamId), warningsSchema, TEAM_LOAD_FAILED);
  const org = useLoad(adminPaths.org, orgChartSchema, ORG_LOAD_FAILED);
  const [team, setTeam] = useState<TeamView | null>(null);
  const [saved, setSaved] = useState<TeamAccessView | null>(null);
  const [reloads, setReloads] = useState(0);
  const view = saved ?? access.value;
  const current = team ?? view?.team ?? null;

  const reloadAll = () => {
    setTeam(null);
    setSaved(null);
    setReloads(value => value + 1);
    access.reload();
    warnings.reload();
    org.reload();
  };

  const label = current?.label ?? null;
  useViewContext(useMemo<ViewSnapshot>(() => ({ view: "admin.team", title: teamSetupTitle(label), focus_id: teamId }),
    [label, teamId]));

  return (
    <section className="flex flex-col gap-6">
      <h1 className="font-heading text-2xl font-semibold text-foreground">Team setup</h1>
      {access.status === "error" && <p role="alert" className="text-sm text-destructive">{access.error}</p>}
      {access.status !== "error" && (view === null || current === null)
        && <p role="status" className="text-sm text-muted-foreground">{LOADING_TEAM}</p>}
      {access.status !== "error" && view !== null && current !== null && <>
        <div className="flex flex-col gap-1">
          <h2 className="text-lg font-semibold">{current.label}</h2>
          <p className="text-sm text-muted-foreground">{teamIdLine(current.id)}</p>
          <Link to={href("orgChart")} className="text-sm underline underline-offset-3">Back to the org chart</Link>
        </div>
        {current.removed && <p className="text-sm text-destructive">{REMOVED_TEAM_LOCKED}</p>}
        <FunctionForm key={`function:${current.version}:${reloads}`} team={current}
          onSaved={answer => {
            setTeam(answer);
            warnings.reload();
            org.reload();
          }}
          onConflict={() => conflictToast(TEAM_CHANGED, reloadAll)} />
        <LoadFailure load={warnings} />
        <WarningsBox warnings={warnings.value ?? []} />
        <LoadFailure load={org} />
        <AccessCard key={`access:${view.access_version}:${reloads}`} view={view} root={org.value?.root ?? null}
          onSaved={setSaved} onConflict={() => conflictToast(ACCESS_CHANGED, reloadAll)} />
      </>}
    </section>
  );
}
