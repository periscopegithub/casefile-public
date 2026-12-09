import { useId, useMemo, useState } from "react";
import { toast } from "sonner";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { Button } from "../ui/button";
import { Label } from "../ui/label";
import { Textarea } from "../ui/textarea";
import type { ReviewWorkspace } from "./reviewContracts";
import { whenText } from "./reviewFormat";
import { WorkspaceState } from "./TasksTab";

const NOTE_LIMIT = 4000;

export function NotesTab({ workspace, error, onRetry, onSaved }: {
  readonly workspace: ReviewWorkspace | null;
  readonly error: string;
  readonly onRetry: () => void;
  readonly onSaved: () => void;
}) {
  const api = useApi();
  const field = useId();
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const notes = useMemo(() => [...(workspace?.notes ?? [])]
    .sort((left, right) => right.created_at.localeCompare(left.created_at)), [workspace]);

  const save = () => {
    if (busy || !body.trim()) return;
    setBusy(true);
    setFailure("");
    api.post("notes", { json: { body } }).json()
      .then(() => {
        setBusy(false);
        setBody("");
        toast.success("Note saved");
        onSaved();
      })
      .catch(async (cause: unknown) => {
        setFailure(await errorMessage(cause));
        setBusy(false);
      });
  };

  return (
    <div className="flex flex-col gap-6">
      <form className="flex flex-col gap-2" onSubmit={event => { event.preventDefault(); save(); }}>
        <Label htmlFor={field}>Record an observation</Label>
        <Textarea id={field} value={body} maxLength={NOTE_LIMIT} onChange={event => setBody(event.target.value)} />
        <div>
          <Button type="submit" disabled={busy || !body.trim()}>{busy ? "Saving…" : "Save note"}</Button>
        </div>
        {failure && <p role="alert" className="text-sm text-destructive">{failure}</p>}
      </form>
      {workspace === null ? <WorkspaceState error={error} onRetry={onRetry} />
        : notes.length === 0 ? <p className="text-sm text-muted-foreground">No notes yet.</p>
          : (
            <ul aria-label="Notes" className="flex flex-col gap-3">
              {notes.map(note => (
                <li key={note.id} className="flex flex-col gap-1 rounded-md border border-border p-3 text-sm">
                  <span className="text-xs text-muted-foreground">{`${note.author} · ${whenText(note.created_at)}`}</span>
                  <p className="whitespace-pre-wrap">{note.body}</p>
                </li>
              ))}
            </ul>
          )}
    </div>
  );
}
