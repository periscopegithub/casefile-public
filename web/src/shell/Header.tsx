import { Link } from "react-router";
import { PanelRight } from "lucide-react";
import { useChanges } from "../api/useChanges";
import { Button } from "../ui/button";
import { Mark } from "./FullPageNotice";
import { LiveStatus } from "./LiveStatus";
import { SearchTrigger } from "./SearchTrigger";
import { UserChip } from "./UserChip";

export type HeaderPane = { readonly open: boolean; readonly toggle: () => void };

function TeamStatus() {
  const { mode, error } = useChanges();
  return <LiveStatus mode={mode} error={error} />;
}

export function Header({ pane, onSearch }: { readonly pane: HeaderPane | null; readonly onSearch: () => void }) {
  return (
    <header className="flex h-14 shrink-0 items-center gap-4 border-b border-border bg-background px-4">
      <Link to="/" aria-label="Ontograph home" className="flex shrink-0 items-center gap-2 text-foreground">
        <Mark className="size-6 text-primary" />
        <span className="text-base font-semibold">Ontograph</span>
      </Link>
      <div className="flex min-w-0 flex-1 justify-center">
        <SearchTrigger onOpen={onSearch} />
      </div>
      <div className="flex shrink-0 items-center gap-3">
        {pane && <TeamStatus />}
        {pane && (
          <Button variant="ghost" size="icon" aria-label="Toggle co-pilot" aria-pressed={pane.open}
            aria-keyshortcuts="Meta+J Control+J" aria-controls="copilot-pane" onClick={pane.toggle}>
            <PanelRight aria-hidden="true" />
          </Button>
        )}
        <UserChip />
      </div>
    </header>
  );
}
