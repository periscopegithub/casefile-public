import { createContext, useContext } from "react";
import { PanelRightClose } from "lucide-react";
import { CoPilotChat, CoPilotHeaderActions, CoPilotProvider } from "../copilot/CoPilotChat";
import { Button } from "../ui/button";
import { ContextBadge } from "./ContextBadge";

export type CoPilotPaneState = {
  readonly open: boolean;
  readonly size: number;
  readonly setOpen: (open: boolean) => void;
  readonly toggle: () => void;
  readonly searchRequest: number;
  readonly requestSearch: () => void;
};

export const CoPilotPaneContext = createContext<CoPilotPaneState | null>(null);

export function useCoPilotPane(): CoPilotPaneState {
  const pane = useContext(CoPilotPaneContext);
  if (!pane) throw new Error("useCoPilotPane needs the app shell");
  return pane;
}

export function CoPilotPane() {
  const { open, setOpen } = useCoPilotPane();
  return (
    <CoPilotProvider>
    <aside id="copilot-pane" aria-label="Co-pilot" hidden={!open}
      className="flex h-full w-full min-w-0 flex-col border-l border-border bg-card text-card-foreground">
      <div className="flex h-14 shrink-0 items-center gap-2 border-b border-border px-3">
        <h2 className="font-heading text-sm font-semibold">Co-pilot</h2>
        <div className="min-w-0 flex-1 truncate">
          <ContextBadge />
        </div>
        <CoPilotHeaderActions />
        <Button variant="ghost" size="icon-sm" aria-label="Collapse co-pilot" onClick={() => setOpen(false)}>
          <PanelRightClose aria-hidden="true" />
        </Button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <CoPilotChat />
      </div>
    </aside>
    </CoPilotProvider>
  );
}
