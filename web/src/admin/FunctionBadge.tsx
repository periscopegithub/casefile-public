import type { TeamFunction } from "../api/contracts";
import { Badge } from "../ui/badge";
import { FUNCTION_LABELS } from "./adminContracts";

export function FunctionBadge({ value }: { readonly value: TeamFunction }) {
  return <Badge variant="secondary">{FUNCTION_LABELS[value]}</Badge>;
}
