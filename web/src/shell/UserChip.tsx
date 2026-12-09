import { LogOut } from "lucide-react";
import { useSession } from "../api/session";
import { Button } from "../ui/button";

export function UserChip() {
  const { session, signOut } = useSession();
  const { user, team } = session;
  return (
    <div className="flex items-center gap-2">
      <div aria-label={`Signed in as ${user.display_name}`} className="flex flex-col items-end leading-tight">
        <span className="text-sm text-foreground">
          {user.display_name} <span className="text-xs text-muted-foreground">{user.staff_id}</span>
        </span>
        <span className="max-w-64 truncate text-xs text-muted-foreground">{team ? team.label : "No Team"}</span>
      </div>
      <Button variant="ghost" onClick={signOut}>
        <LogOut aria-hidden="true" />
        Sign out
      </Button>
    </div>
  );
}
