import { PromptChip } from "./PromptChip";
import type { StepInput } from "./uiActions";

export function NextStepChips<T extends StepInput>({ steps, askBlocked, onSelect }: {
  readonly steps: readonly T[];
  readonly askBlocked: boolean;
  readonly onSelect: (step: T) => void;
}) {
  if (steps.length === 0) return null;
  return (
    <div role="toolbar" aria-label="Next steps" className="flex flex-wrap gap-2 pt-2">
      {steps.map((step, index) => (
        <PromptChip
          key={`${step.label}-${index}`}
          label={step.label}
          disabled={step.action === "ask" && askBlocked}
          onClick={() => onSelect(step)}
        />
      ))}
    </div>
  );
}
