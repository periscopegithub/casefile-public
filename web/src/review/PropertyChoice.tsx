import { formatValue } from "../entities/entityFormat";
import type { PropertyChange } from "./reviewContracts";

export function PropertyChoice({ change, selection }: {
  readonly change: PropertyChange;
  readonly selection: { readonly reason: string } | null;
}) {
  const { assertion, previous } = change;
  return (
    <div className="flex flex-col gap-1 rounded-md border border-border p-3 text-sm">
      <h3 className="font-medium">{`${assertion.property_name} for ${change.object_name}`}</h3>
      <p className="text-muted-foreground">
        {previous.present ? `Was: ${formatValue(previous.value)}` : "Was: no value"}
      </p>
      <p>{`Now: ${formatValue(assertion.value)}`}</p>
      {selection && <p>{`Reason: ${selection.reason}`}</p>}
      {assertion.source_date && <p className="text-xs text-muted-foreground">{`Source date: ${assertion.source_date}`}</p>}
    </div>
  );
}
