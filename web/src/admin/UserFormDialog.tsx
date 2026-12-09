import { useId, useState } from "react";
import type { FormEvent } from "react";
import { toast } from "sonner";
import { useApi } from "../api/session";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { Button } from "../ui/button";
import { Checkbox } from "../ui/checkbox";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "../ui/dialog";
import { Input } from "../ui/input";
import { displayNameProblem, staffIdProblem } from "./adminContracts";
import type { OrgTeam, UpdateUser, UserView } from "./adminContracts";
import { adminFailure, createUser, updateUser } from "./adminRequests";
import { addedUserToast, savedUserToast } from "./adminText";
import { joinableTeams } from "./orgTree";

export type UserFormMode = { readonly kind: "add" } | { readonly kind: "edit"; readonly user: UserView };

type Fields = { readonly staff_id: string; readonly display_name: string; readonly sign_in_email: string;
  readonly team_id: string; readonly is_admin: boolean };

function startingFields(mode: UserFormMode): Fields {
  if (mode.kind === "add") return { staff_id: "", display_name: "", sign_in_email: "", team_id: "", is_admin: false };
  const { user } = mode;
  return { staff_id: user.staff_id, display_name: user.display_name, sign_in_email: user.sign_in_email ?? "",
    team_id: user.team?.id ?? "", is_admin: user.is_admin };
}

const emailOrNull = (value: string) => value.trim() === "" ? null : value.trim();
const teamOrNull = (value: string) => value === "" ? null : value;

function changes(user: UserView, fields: Fields): Omit<UpdateUser, "expected_version"> {
  const changed: { display_name?: string; sign_in_email?: string | null; team_id?: string | null;
    is_admin?: boolean } = {};
  const name = fields.display_name.trim();
  if (name !== user.display_name) changed.display_name = name;
  const email = emailOrNull(fields.sign_in_email);
  if (email !== user.sign_in_email) changed.sign_in_email = email;
  const team = teamOrNull(fields.team_id);
  if (team !== (user.team?.id ?? null)) changed.team_id = team;
  if (fields.is_admin !== user.is_admin) changed.is_admin = fields.is_admin;
  return changed;
}

export function UserFormDialog({ mode, root, onClose, onSaved }: {
  readonly mode: UserFormMode; readonly root: OrgTeam | null; readonly onClose: () => void;
  readonly onSaved: (user: UserView) => void;
}) {
  const api = useApi();
  const id = useId();
  const [fields, setFields] = useState<Fields>(() => startingFields(mode));
  const [busy, setBusy] = useState(false);
  const [refusal, setRefusal] = useState("");
  const editing = mode.kind === "edit" ? mode.user : null;
  const changed = editing ? changes(editing, fields) : null;
  const unchanged = changed !== null && Object.keys(changed).length === 0;
  const teams = root ? joinableTeams(root) : [];
  const removedTeam = editing?.team?.removed ? editing.team : null;
  const set = <K extends keyof Fields>(key: K, value: Fields[K]) => setFields(previous => ({ ...previous, [key]: value }));

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || unchanged) return;
    const problem = (editing ? null : staffIdProblem(fields.staff_id)) ?? displayNameProblem(fields.display_name);
    if (problem !== null) { setRefusal(problem); return; }
    setBusy(true); setRefusal("");
    try {
      if (editing) {
        const user = await updateUser(api, editing.staff_id, { expected_version: editing.version, ...changed });
        toast.success(savedUserToast(user.staff_id));
        onSaved(user);
      } else {
        const user = await createUser(api, { staff_id: fields.staff_id, display_name: fields.display_name.trim(),
          sign_in_email: emailOrNull(fields.sign_in_email), team_id: teamOrNull(fields.team_id),
          is_admin: fields.is_admin });
        toast.success(addedUserToast(user.display_name, user.staff_id));
        onSaved(user);
      }
    } catch (cause: unknown) {
      setRefusal((await adminFailure(cause)).message);
      setBusy(false);
    }
  }

  const labelled = (key: string, label: string) =>
    <label htmlFor={`${id}-${key}`} className="text-sm font-medium text-foreground">{label}</label>;

  return (
    <Dialog open onOpenChange={next => { if (!next && !busy) onClose(); }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{editing ? "Edit user" : "Add user"}</DialogTitle>
        </DialogHeader>
        <form noValidate className="flex flex-col gap-3" onSubmit={event => { void submit(event); }}>
          <div className="flex flex-col gap-1.5">
            {labelled("staff", "Staff ID")}
            <Input id={`${id}-staff`} value={fields.staff_id} readOnly={editing !== null}
              className={editing ? "text-muted-foreground" : undefined}
              onChange={event => set("staff_id", event.target.value)} />
          </div>
          <div className="flex flex-col gap-1.5">
            {labelled("name", "Name")}
            <Input id={`${id}-name`} value={fields.display_name} onChange={event => set("display_name", event.target.value)} />
          </div>
          <div className="flex flex-col gap-1.5">
            {labelled("email", "Sign-in e-mail")}
            <Input id={`${id}-email`} type="email" value={fields.sign_in_email}
              onChange={event => set("sign_in_email", event.target.value)} />
          </div>
          <div className="flex flex-col gap-1.5">
            {labelled("team", "Team")}
            <select id={`${id}-team`} className={SELECT_CLASS} value={fields.team_id}
              onChange={event => set("team_id", event.target.value)}>
              <option value="">No Team</option>
              {removedTeam && <option value={removedTeam.id}>{removedTeam.label}</option>}
              {teams.map(team => <option key={team.id} value={team.id}>{team.label}</option>)}
            </select>
          </div>
          <label className="flex items-center gap-2 text-sm text-foreground">
            <Checkbox aria-label="System admin" aria-labelledby={`${id}-admin`} checked={fields.is_admin}
              onCheckedChange={checked => set("is_admin", checked)} />
            <span id={`${id}-admin`}>System admin</span>
          </label>
          {refusal && <p role="alert" className="text-sm text-destructive">{refusal}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" disabled={busy} onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={busy || unchanged}>
              {busy ? "Saving…" : editing ? "Save changes" : "Add user"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
