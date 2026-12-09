import { useId, useState } from "react";
import { toast } from "sonner";
import type { TeamFunction } from "../api/contracts";
import { useApi } from "../api/session";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { Button } from "../ui/button";
import { FUNCTION_LABELS, FUNCTIONS } from "./adminContracts";
import type { TeamView } from "./adminContracts";
import { adminFailure, updateTeam } from "./adminRequests";
import { FUNCTION_SAVED } from "./adminText";

export function FunctionForm({ team, onSaved, onConflict }: {
  readonly team: TeamView; readonly onSaved: (team: TeamView) => void; readonly onConflict: () => void;
}) {
  const api = useApi();
  const id = useId();
  const [value, setValue] = useState<TeamFunction>(team.function);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");

  const save = async () => {
    setBusy(true);
    setProblem("");
    try {
      const answer = await updateTeam(api, team.id, { expected_version: team.version, function: value });
      toast.success(FUNCTION_SAVED);
      onSaved(answer);
    } catch (cause: unknown) {
      const failure = await adminFailure(cause);
      if (failure.status === 409) onConflict();
      else setProblem(failure.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-2">
      <label htmlFor={id} className="text-sm font-medium">Function</label>
      <div className="flex items-center gap-3">
        <select id={id} className={`${SELECT_CLASS} max-w-xs`} value={value} disabled={team.removed || busy}
          onChange={event => setValue(event.target.value as TeamFunction)}>
          {FUNCTIONS.map(option => <option key={option} value={option}>{FUNCTION_LABELS[option]}</option>)}
        </select>
        <Button type="button" variant="outline" disabled={team.removed || busy || value === team.function}
          onClick={() => void save()}>
          {busy ? "Saving…" : "Save function"}
        </Button>
      </div>
      {problem && <p role="alert" className="text-sm text-destructive">{problem}</p>}
    </div>
  );
}
