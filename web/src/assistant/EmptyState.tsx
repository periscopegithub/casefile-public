import {MessageSquareText} from "lucide-react";
import type {ComposerMode} from "./commands";

const modeNotes: Readonly<Record<ComposerMode, string>> = {
  evidence_search: "Search evidence finds passages in the sources you can read and quotes them. No AI is used.",
  personal: "Ask AI reads the sources you can read and answers with numbered citations. Check each citation before you rely on it.",
};

export function EmptyState({mode}: {readonly mode: ComposerMode}) {
  return <div className="chat-empty flex flex-col gap-3 px-1 py-6 text-sm">
    <div className="flex items-center gap-2"><MessageSquareText size={20} aria-hidden="true" className="shrink-0 text-primary" />
      <h3 className="text-base font-semibold">Ask about what you see</h3></div>
    <p className="text-muted-foreground">The co-pilot reads the screen you are on and answers with numbered citations. It never changes data:
      every change is a proposal that an approver reviews.</p>
    <p>{modeNotes[mode]}</p>
    <p className="text-xs text-muted-foreground">Tip: Page Up and Page Down move between turns.</p>
  </div>;
}
