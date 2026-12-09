import { useState } from "react";
import { toast } from "sonner";
import { useApi } from "../api/session";
import { cn } from "../lib/utils";
import { Button } from "../ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ui/table";
import type { UserView } from "./adminContracts";
import { adminFailure, updateUser } from "./adminRequests";
import { activatedToast, deactivatedToast } from "./adminText";

function emailCell(email: string | null) {
  if (email === null) return "—";
  const at = email.indexOf("@");
  return at < 0 ? email : <>{email.slice(0, at)}<wbr />{email.slice(at)}</>;
}

export function UsersTable({ users, onEdit, onChanged }: {
  readonly users: readonly UserView[]; readonly onEdit: (user: UserView) => void; readonly onChanged: () => void;
}) {
  const api = useApi();
  const [busy, setBusy] = useState<string | null>(null);
  const [refusals, setRefusals] = useState<Readonly<Record<string, string>>>({});
  const refuse = (staffId: string, message: string) => setRefusals(previous => {
    const { [staffId]: _dropped, ...rest } = previous;
    return message ? { ...rest, [staffId]: message } : rest;
  });

  async function setActive(user: UserView, active: boolean) {
    if (busy !== null) return;
    setBusy(user.staff_id); refuse(user.staff_id, "");
    try {
      await updateUser(api, user.staff_id, { expected_version: user.version, active });
      toast.success(active ? activatedToast(user.staff_id) : deactivatedToast(user.staff_id));
      onChanged();
    } catch (cause: unknown) {
      refuse(user.staff_id, (await adminFailure(cause)).message);
    } finally {
      setBusy(null);
    }
  }

  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Staff ID</TableHead>
          <TableHead>Name</TableHead>
          <TableHead>Sign-in e-mail</TableHead>
          <TableHead>Team</TableHead>
          <TableHead>Admin</TableHead>
          <TableHead>Active</TableHead>
          <TableHead>Actions</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {users.map(user => {
          const refusal = refusals[user.staff_id];
          return (
            <TableRow key={user.staff_id}>
              <TableCell className="font-mono text-xs">{user.staff_id}</TableCell>
              <TableCell className="whitespace-normal">{user.display_name}</TableCell>
              <TableCell className="whitespace-normal text-muted-foreground">{emailCell(user.sign_in_email)}</TableCell>
              <TableCell className={cn("whitespace-normal", user.team?.removed && "text-muted-foreground")}>
                {user.team?.label ?? "No Team"}
              </TableCell>
              <TableCell>{user.is_admin ? "Yes" : "No"}</TableCell>
              <TableCell className={user.active ? undefined : "text-muted-foreground"}>
                {user.active ? "Active" : "Inactive"}
              </TableCell>
              <TableCell>
                <div className="flex items-center gap-2">
                  <Button type="button" variant="outline" size="sm" onClick={() => onEdit(user)}>Edit</Button>
                  <Button type="button" variant="outline" size="sm" disabled={busy !== null}
                    onClick={() => { void setActive(user, !user.active); }}>
                    {user.active ? "Deactivate" : "Activate"}
                  </Button>
                </div>
                {refusal && <p role="alert" className="mt-1 text-sm whitespace-normal text-destructive">{refusal}</p>}
              </TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}
