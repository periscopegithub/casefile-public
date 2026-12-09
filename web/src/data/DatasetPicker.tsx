import { useId } from "react";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { Label } from "../ui/label";
import type { Dataset } from "./datasetContracts";

export function DatasetPicker({ datasets, value, onChange, label = "Dataset" }: {
  readonly datasets: readonly Dataset[];
  readonly value: string;
  readonly onChange: (id: string) => void;
  readonly label?: string;
}) {
  const id = useId();
  const known = value === "" || datasets.some(dataset => dataset.id === value);
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      <select id={id} className={SELECT_CLASS} value={value} onChange={event => onChange(event.target.value)}>
        <option value="">Choose a dataset</option>
        {!known && <option value={value} disabled>Unavailable dataset</option>}
        {datasets.map(dataset => (
          <option key={dataset.id} value={dataset.id}>
            {`${dataset.name} · ${dataset.kind === "object" ? "Objects" : "Relationships"}`}
          </option>
        ))}
      </select>
    </div>
  );
}
