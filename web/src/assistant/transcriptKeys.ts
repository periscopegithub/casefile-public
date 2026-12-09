export type TranscriptKey = {
  readonly key: string; readonly ctrlKey: boolean; readonly altKey: boolean; readonly metaKey: boolean; readonly shiftKey: boolean;
};
export type TranscriptTarget = number | "before" | "after";

export function transcriptTarget(event: TranscriptKey, index: number, count: number): TranscriptTarget | null {
  if (index < 0 || index >= count || event.altKey || event.metaKey || event.shiftKey) return null;
  if (event.ctrlKey) return event.key === "End" ? "after" : event.key === "Home" ? "before" : null;
  const next = event.key === "PageDown" ? index + 1 : event.key === "PageUp" ? index - 1 : -1;
  return next >= 0 && next < count ? next : null;
}
