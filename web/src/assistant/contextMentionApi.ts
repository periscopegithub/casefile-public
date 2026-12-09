import type { KyInstance } from "ky";
import { entitySearchSchema, type EntityHit } from "../api/contracts";

function queryText(query: string): string {
  const text = query.trim();
  if (text.length > 200) throw new RangeError("Context search is limited to 200 characters.");
  return text;
}

export async function searchMentionObjects(api: KyInstance, query: string, signal: AbortSignal): Promise<readonly EntityHit[]> {
  const q = queryText(query);
  if (!q) return [];
  return entitySearchSchema.parse(await api.get("entities/search", { searchParams: { q }, signal }).json()).items;
}
