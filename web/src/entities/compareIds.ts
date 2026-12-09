export const COMPARE_LIMIT = "Compare 2 to 10 entities.";

export function parseCompareIds(raw: string | null): string[] {
  if (!raw) return [];
  return raw.split(",").map(id => id.trim()).filter(id => id.length > 0);
}

export function validCompare(ids: readonly string[]): boolean {
  return ids.length >= 2 && ids.length <= 10 && new Set(ids).size === ids.length;
}
