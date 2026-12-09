import type { ReactNode } from "react";
import { PanelRightOpen, Search } from "lucide-react";
import { Button } from "../ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "../ui/tooltip";
import { useCoPilotPane } from "./CoPilotPane";

function RailButton({ label, onClick, children }: {
  readonly label: string; readonly onClick: () => void; readonly children: ReactNode;
}) {
  return (
    <Tooltip>
      <TooltipTrigger render={<Button variant="ghost" size="icon-sm" aria-label={label} aria-controls="copilot-pane" onClick={onClick} />}>
        {children}
      </TooltipTrigger>
      <TooltipContent side="left">{label}</TooltipContent>
    </Tooltip>
  );
}

export function EdgeRail() {
  const { setOpen, requestSearch } = useCoPilotPane();
  return (
    <div id="copilot-rail" role="toolbar" aria-label="Co-pilot rail" aria-orientation="vertical"
      className="flex w-9 shrink-0 flex-col items-center gap-1 border-l border-border bg-card py-3">
      <RailButton label="Open co-pilot" onClick={() => setOpen(true)}>
        <PanelRightOpen aria-hidden="true" />
      </RailButton>
      <RailButton label="Search conversations" onClick={() => { setOpen(true); requestSearch(); }}>
        <Search aria-hidden="true" />
      </RailButton>
    </div>
  );
}
