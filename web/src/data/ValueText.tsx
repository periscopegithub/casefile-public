import type { JsonValue } from "../entities/entityContracts";
import { valueText } from "./dataFormat";

export function ValueText({ value }: { readonly value: JsonValue | undefined }) {
  return <pre className="m-0 max-w-full whitespace-pre-wrap break-words font-mono text-xs">{valueText(value)}</pre>;
}
