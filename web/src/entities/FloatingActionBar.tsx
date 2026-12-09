import { Button } from "../ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "../ui/tooltip";
import { MAX_COMPARE } from "./entityUrlState";

export function FloatingActionBar({ count, onCompare, onClear }: {
  readonly count: number;
  readonly onCompare: () => void;
  readonly onClear: () => void;
}) {
  if (count < 2) return null;
  const tooMany = count > MAX_COMPARE;
  const label = `Compare ${count} selected entities side by side`;
  return (
    <div role="toolbar" aria-label={`Entity comparison actions: ${count} entities selected`}
      className="sticky bottom-6 z-40 mx-auto flex w-fit items-center gap-3 rounded-lg border border-primary/60 bg-card px-4 py-3 shadow-2xl shadow-primary/20">
      <span className="text-xs font-semibold text-muted-foreground">{count} selected</span>
      {tooMany ? (
        <Tooltip>
          <TooltipTrigger render={<Button size="sm" aria-label={label} aria-disabled="true"
            className="cursor-not-allowed opacity-50" onClick={event => event.preventDefault()} />}>
            Compare
          </TooltipTrigger>
          <TooltipContent>Maximum 10 entities</TooltipContent>
        </Tooltip>
      ) : (
        <Button size="sm" aria-label={label} onClick={onCompare}>Compare</Button>
      )}
      <Button variant="ghost" size="sm" aria-label="Clear entity selection" onClick={onClear}>Clear</Button>
    </div>
  );
}
