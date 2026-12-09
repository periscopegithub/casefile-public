import { useCallback, useEffect, useRef, useState } from "react";
import { PromptChip } from "./PromptChip";
import type { StepInput } from "./uiActions";

export function QuickAskRow<T extends StepInput>({ items, askBlocked, onSelect }: {
  readonly items: readonly T[];
  readonly askBlocked: boolean;
  readonly onSelect: (item: T) => void;
}) {
  const rowRef = useRef<HTMLDivElement>(null);
  const [showLeft, setShowLeft] = useState(false);
  const [showRight, setShowRight] = useState(false);

  const updateFades = useCallback(() => {
    const row = rowRef.current;
    if (!row) return;
    setShowLeft(row.scrollLeft > 0);
    setShowRight(row.scrollLeft < row.scrollWidth - row.clientWidth - 1);
  }, []);

  useEffect(() => { updateFades(); }, [items, updateFades]);

  useEffect(() => {
    const row = rowRef.current;
    if (!row || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => updateFades());
    observer.observe(row);
    return () => observer.disconnect();
  }, [items.length, updateFades]);

  if (items.length === 0) return null;

  return (
    <div className="relative shrink-0">
      <div
        ref={rowRef}
        onScroll={updateFades}
        role="toolbar"
        aria-label="Suggestions for this view"
        className="flex h-10 items-center gap-2 overflow-x-auto border-t border-border bg-card px-4 py-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
      >
        {items.map((item, index) => (
          <PromptChip
            key={`${item.label}-${index}`}
            label={item.label}
            disabled={item.action === "ask" && askBlocked}
            onClick={() => onSelect(item)}
          />
        ))}
      </div>
      {showLeft && (
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-y-0 left-0 z-10 w-7 bg-gradient-to-r from-card to-transparent"
        />
      )}
      {showRight && (
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-y-0 right-0 z-10 w-7 bg-gradient-to-l from-card to-transparent"
        />
      )}
    </div>
  );
}
