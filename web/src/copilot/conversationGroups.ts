import type { Conversation } from "../assistant/chatContracts";

export const DATE_GROUPS = ["Today", "Yesterday", "This week", "This month", "Older"] as const;
export type DateGroup = (typeof DATE_GROUPS)[number];

const DAY_MS = 86400000;

function dayNumber(date: Date): number {
  return Math.round(new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime() / DAY_MS);
}

export function dateGroup(updatedAt: string, now: Date): DateGroup {
  const updated = new Date(updatedAt);
  if (Number.isNaN(updated.getTime())) return "Older";
  const days = dayNumber(now) - dayNumber(updated);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days <= 6) return "This week";
  if (days <= 29) return "This month";
  return "Older";
}

type Row = { readonly conversation: Conversation } | Conversation;

function updatedAt(row: Row): string {
  return "conversation" in row ? row.conversation.updated_at : row.updated_at;
}

export function groupConversations<T extends Row>(rows: readonly T[], now: Date):
  readonly { readonly group: DateGroup; readonly rows: readonly T[] }[] {
  const groups = new Map<DateGroup, T[]>();
  for (const row of rows) {
    const group = dateGroup(updatedAt(row), now);
    groups.set(group, [...groups.get(group) ?? [], row]);
  }
  return DATE_GROUPS.flatMap(group => {
    const items = groups.get(group);
    return items ? [{ group, rows: items }] : [];
  });
}
