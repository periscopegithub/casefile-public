import { useChanges } from "../api/useChanges";
import { useLoad } from "../data/useLoad";
import { typeRegistrySchema } from "../typeContracts";
import type { TypeRegistry } from "../typeContracts";

export const TYPES_FAILED = "Unable to load the types. Check your connection and try again.";

export function useTypeRegistry(): { readonly registry: TypeRegistry | null; readonly error: string;
  readonly reload: () => void } {
  const { value, error, reload } = useLoad("types", typeRegistrySchema, TYPES_FAILED);
  useChanges({ onChange: entry => { if (entry.topics.includes("types")) reload(); }, onRestart: reload });
  return { registry: value, error, reload };
}
