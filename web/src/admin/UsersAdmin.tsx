import { useMemo, useState } from "react";
import { useViewContext } from "../copilot/viewContext";
import type { ViewSnapshot } from "../copilot/viewContextContract";
import { useLoad } from "../data/useLoad";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { orgChartSchema, userListSchema } from "./adminContracts";
import type { UserView } from "./adminContracts";
import { adminPaths } from "./adminRequests";
import { LOADING_USERS, NO_USERS_MATCH, ORG_LOAD_FAILED, USERS_LOAD_FAILED } from "./adminText";
import { sortedTeams } from "./orgTree";
import { UserFormDialog } from "./UserFormDialog";
import type { UserFormMode } from "./UserFormDialog";
import { UsersTable } from "./UsersTable";

function matches(user: UserView, search: string, team: string): boolean {
  if (team === "none" ? user.team !== null : team !== "" && user.team?.id !== team) return false;
  const needle = search.trim().toLowerCase();
  if (needle === "") return true;
  return [user.staff_id, user.display_name, user.sign_in_email ?? ""]
    .some(value => value.toLowerCase().includes(needle));
}

export function UsersAdmin() {
  const users = useLoad(adminPaths.users, userListSchema, USERS_LOAD_FAILED);
  const chart = useLoad(adminPaths.org, orgChartSchema, ORG_LOAD_FAILED);
  const [search, setSearch] = useState("");
  const [team, setTeam] = useState("");
  const [dialog, setDialog] = useState<UserFormMode | null>(null);
  const root = chart.value?.root ?? null;
  const teams = useMemo(() => root ? sortedTeams(root) : [], [root]);
  const shown = useMemo(() => (users.value ?? []).filter(user => matches(user, search, team)),
    [users.value, search, team]);
  const snapshot = useMemo<ViewSnapshot>(() => ({ view: "admin.users", title: "Users", query: search }), [search]);
  useViewContext(snapshot);

  return (
    <section className="flex flex-col gap-4">
      <div className="flex items-center gap-3">
        <h1 className="font-heading text-2xl font-semibold text-foreground">Users</h1>
        <Button type="button" className="ml-auto" onClick={() => setDialog({ kind: "add" })}>Add user</Button>
      </div>
      <div className="flex items-center gap-3">
        <Input aria-label="Search users" placeholder="Search users" value={search} className="max-w-sm"
          onChange={event => setSearch(event.target.value)} />
        <select aria-label="Team filter" className={`${SELECT_CLASS} max-w-sm`} value={team}
          onChange={event => setTeam(event.target.value)}>
          <option value="">All Teams</option>
          <option value="none">No Team</option>
          {teams.map(option => <option key={option.id} value={option.id}>{option.label}</option>)}
        </select>
      </div>
      {users.status === "error" && (
        <div className="flex items-center gap-3">
          <p role="alert" className="text-sm text-destructive">{users.error}</p>
          <Button type="button" variant="outline" size="sm" onClick={users.reload}>Retry</Button>
        </div>
      )}
      {chart.status === "error" && (
        <div className="flex items-center gap-3">
          <p role="alert" className="text-sm text-destructive">{chart.error}</p>
          <Button type="button" variant="outline" size="sm" onClick={chart.reload}>Retry</Button>
        </div>
      )}
      {users.value === null && users.status !== "error" && (
        <p role="status" className="text-sm text-muted-foreground">{LOADING_USERS}</p>
      )}
      {users.value !== null && (
        <div className="rounded-xl border border-border bg-card p-3">
          <UsersTable users={shown} onEdit={user => setDialog({ kind: "edit", user })} onChanged={users.reload} />
          {shown.length === 0 && <p className="p-2 text-sm text-muted-foreground">{NO_USERS_MATCH}</p>}
        </div>
      )}
      {dialog !== null && (
        <UserFormDialog mode={dialog} root={root} onClose={() => setDialog(null)}
          onSaved={() => { setDialog(null); users.reload(); }} />
      )}
    </section>
  );
}
