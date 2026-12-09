export type ComposerMode = "evidence_search" | "personal";
export type CommandContext = {
  readonly canCreate: boolean;
  readonly aiReady: boolean;
  readonly graphAvailable: boolean;
  readonly newConversation: () => void;
  readonly setMode: (mode: ComposerMode) => void;
  readonly showGraph: () => void;
};
export type AssistantCommand = {
  readonly label: string;
  readonly available: (context: CommandContext) => boolean;
  readonly run: (context: CommandContext) => void;
};

// Tested plugins can add named commands without changing the composer.
export const command = new Map<string, AssistantCommand>([
  ["new", {label: "New conversation", available: context => context.canCreate, run: context => context.newConversation()}],
  ["search", {label: "Search evidence", available: () => true, run: context => context.setMode("evidence_search")}],
  ["ask", {label: "Ask AI", available: context => context.aiReady, run: context => context.setMode("personal")}],
  ["graph", {label: "Show selected object in graph", available: context => context.graphAvailable, run: context => context.showGraph()}],
]);
