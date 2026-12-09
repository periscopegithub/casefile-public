import { Search } from "lucide-react";

function isApple(): boolean {
  if (typeof navigator === "undefined") return false;
  return /Mac|iPhone|iPad/.test(navigator.platform) || /Mac|iPhone|iPad/.test(navigator.userAgent);
}

export function SearchTrigger({ onOpen }: { readonly onOpen: () => void }) {
  return (
    <button
      type="button"
      aria-label="Search entities and pages"
      aria-keyshortcuts="Meta+K Control+K"
      onClick={onOpen}
      className="flex h-8 w-full max-w-md items-center gap-2 rounded-lg border border-border bg-muted/50 px-3 text-sm text-muted-foreground transition-colors outline-none hover:bg-muted hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50"
    >
      <Search className="size-4" aria-hidden="true" />
      <span>Search…</span>
      <kbd className="ml-auto rounded border border-border bg-background px-1.5 font-mono text-[11px] text-muted-foreground">
        {isApple() ? "⌘K" : "Ctrl K"}
      </kbd>
    </button>
  );
}
