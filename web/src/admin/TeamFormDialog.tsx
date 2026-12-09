import { useId, useState } from "react";
import type { FormEvent } from "react";
import { toast } from "sonner";
import type { TeamFunction } from "../api/contracts";
import { useApi } from "../api/session";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { Button } from "../ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "../ui/dialog";
import { Input } from "../ui/input";
import { FUNCTIONS, FUNCTION_LABELS, teamFieldProblem } from "./adminContracts";
import type { OrgTeam, TeamView, UpdateTeam } from "./adminContracts";
import { adminFailure, createTeam, updateTeam } from "./adminRequests";
import { addedTeamToast, savedTeamToast, underParent } from "./adminText";
import { moveTargets } from "./orgTree";

export type TeamFormMode = { readonly kind: "add"; readonly parent: TeamView }
  | { readonly kind: "edit"; readonly team: TeamView };

type Fields = { readonly department: string; readonly market: string; readonly region: string;
  readonly function: TeamFunction; readonly parent_id: string };

function startingFields(mode: TeamFormMode): Fields {
  if (mode.kind === "add") return { department: "", market: "", region: "", function: "read", parent_id: mode.parent.id };
  const { team } = mode;
  return { department: team.department, market: team.market, region: team.region, function: team.function,
    parent_id: team.parent_id ?? "" };
}

function changes(team: TeamView, fields: Fields): Omit<UpdateTeam, "expected_version"> {
  const changed: { department?: string; market?: string; region?: string; function?: TeamFunction;
    parent_id?: string } = {};
  for (const key of ["department", "market", "region"] as const) {
    const value = fields[key].trim();
    if (value !== team[key]) changed[key] = value;
  }
  if (fields.function !== team.function) changed.function = fields.function;
  if (team.parent_id !== null && fields.parent_id !== team.parent_id) changed.parent_id = fields.parent_id;
  return changed;
}

export function TeamFormDialog({ mode, root, onClose, onSaved }: {
  readonly mode: TeamFormMode; readonly root: OrgTeam; readonly onClose: () => void;
  readonly onSaved: (view: TeamView) => void;
}) {
  const api = useApi();
  const id = useId();
  const [fields, setFields] = useState<Fields>(() => startingFields(mode));
  const [busy, setBusy] = useState(false);
  const [refusal, setRefusal] = useState("");
  const editing = mode.kind === "edit" ? mode.team : null;
  const movable = editing !== null && editing.parent_id !== null;
  const changed = editing ? changes(editing, fields) : null;
  const unchanged = changed !== null && Object.keys(changed).length === 0;
  const set = <K extends keyof Fields>(key: K, value: Fields[K]) => setFields(previous => ({ ...previous, [key]: value }));

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || unchanged) return;
    const problem = teamFieldProblem(fields);
    if (problem !== null) { setRefusal(problem); return; }
    setBusy(true); setRefusal("");
    try {
      if (mode.kind === "add") {
        const view = await createTeam(api, { parent_id: mode.parent.id, department: fields.department.trim(),
          market: fields.market.trim(), region: fields.region.trim(), function: fields.function });
        toast.success(addedTeamToast(view.label));
        onSaved(view);
      } else {
        const view = await updateTeam(api, mode.team.id, { expected_version: mode.team.version, ...changed });
        toast.success(savedTeamToast(view.label));
        onSaved(view);
      }
    } catch (cause: unknown) {
      setRefusal((await adminFailure(cause)).message);
      setBusy(false);
    }
  }

  const field = (key: "department" | "market" | "region", label: string) => (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={`${id}-${key}`} className="text-sm font-medium text-foreground">{label}</label>
      <Input id={`${id}-${key}`} value={fields[key]} onChange={event => set(key, event.target.value)} />
    </div>
  );

  return (
    <Dialog open onOpenChange={next => { if (!next && !busy) onClose(); }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{mode.kind === "add" ? "Add child Team" : "Edit Team"}</DialogTitle>
          <DialogDescription>{mode.kind === "add" ? underParent(mode.parent.label) : mode.team.label}</DialogDescription>
        </DialogHeader>
        <form noValidate className="flex flex-col gap-3" onSubmit={event => { void submit(event); }}>
          {field("department", "Department")}
          {field("market", "Market")}
          {field("region", "Region")}
          <div className="flex flex-col gap-1.5">
            <label htmlFor={`${id}-function`} className="text-sm font-medium text-foreground">Function</label>
            <select id={`${id}-function`} className={SELECT_CLASS} value={fields.function}
              onChange={event => set("function", event.target.value as TeamFunction)}>
              {FUNCTIONS.map(value => <option key={value} value={value}>{FUNCTION_LABELS[value]}</option>)}
            </select>
          </div>
          {movable && (
            <div className="flex flex-col gap-1.5">
              <label htmlFor={`${id}-parent`} className="text-sm font-medium text-foreground">Move under</label>
              <select id={`${id}-parent`} className={SELECT_CLASS} value={fields.parent_id}
                onChange={event => set("parent_id", event.target.value)}>
                {moveTargets(root, editing.id).map(target =>
                  <option key={target.id} value={target.id}>{target.label}</option>)}
              </select>
            </div>
          )}
          {refusal && <p role="alert" className="text-sm text-destructive">{refusal}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" disabled={busy} onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={busy || unchanged}>
              {busy ? "Saving…" : mode.kind === "add" ? "Add Team" : "Save changes"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
