import { cn } from "../lib/utils";

export function PromptChip({ label, disabled = false, onClick }: {
  readonly label: string;
  readonly disabled?: boolean | undefined;
  readonly onClick: () => void;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "shrink-0 rounded-md border border-border bg-card px-3 py-1.5 text-sm text-foreground transition-colors hover:bg-muted whitespace-nowrap",
        disabled && "opacity-50",
      )}
    >
      {label}
    </button>
  );
}
