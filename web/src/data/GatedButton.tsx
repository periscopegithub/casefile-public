import type { ComponentProps } from "react";
import { Button } from "../ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "../ui/tooltip";

type ButtonLook = Pick<ComponentProps<typeof Button>, "variant" | "size">;

export function GatedButton({ label, reason, variant, size }: {
  readonly label: string; readonly reason: string;
  readonly variant?: ButtonLook["variant"]; readonly size?: ButtonLook["size"];
}) {
  return (
    <Tooltip>
      <TooltipTrigger render={<Button variant={variant} size={size} aria-disabled="true"
        className="cursor-not-allowed opacity-50" onClick={event => event.preventDefault()} />}>
        {label}
      </TooltipTrigger>
      <TooltipContent>{reason}</TooltipContent>
    </Tooltip>
  );
}
