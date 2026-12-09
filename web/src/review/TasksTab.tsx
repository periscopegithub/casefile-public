import { useState } from "react";
import { ProposalDialog } from "../proposals/ProposalDialog";
import { taskDraft } from "../proposals/proposalDraft";
import { Badge } from "../ui/badge";
import { Button } from "../ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ui/table";
import type { ReviewWorkspace } from "./reviewContracts";

export function WorkspaceState({ error, onRetry }: { readonly error: string; readonly onRetry: () => void }) {
  if (!error) return <p role="status" className="text-sm text-muted-foreground">Loading…</p>;
  return (
    <div className="flex flex-col items-start gap-3">
      <p role="alert" className="text-sm text-destructive">{error}</p>
      <Button variant="outline" onClick={onRetry}>Retry</Button>
    </div>
  );
}

export function TasksTab({ workspace, error, onRetry }: {
  readonly workspace: ReviewWorkspace | null;
  readonly error: string;
  readonly onRetry: () => void;
}) {
  const [proposing, setProposing] = useState(false);
  return (
    <div className="flex flex-col gap-4">
      <div>
        <Button variant="outline" onClick={() => setProposing(true)}>Propose a task</Button>
      </div>
      {workspace === null ? <WorkspaceState error={error} onRetry={onRetry} />
        : workspace.tasks.length === 0
          ? <p className="text-sm text-muted-foreground">No tasks yet. Approved task proposals appear here.</p>
          : (
            <Table aria-label="Tasks">
              <TableHeader>
                <TableRow>
                  <TableHead>Title</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Assigned to</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {workspace.tasks.map(task => (
                  <TableRow key={task.id}>
                    <TableCell>{task.title}</TableCell>
                    <TableCell>
                      <Badge variant={task.status === "open" ? "secondary" : "outline"}>
                        {task.status === "open" ? "Open" : "Done"}
                      </Badge>
                    </TableCell>
                    <TableCell>{task.assigned_to}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
      {proposing && <ProposalDialog draft={taskDraft("")} onClose={() => setProposing(false)} />}
    </div>
  );
}
