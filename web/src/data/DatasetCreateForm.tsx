import { useId, useState } from "react";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { Label } from "../ui/label";
import { datasetKindSchema } from "./datasetContracts";
import type { CreateDataset, DatasetTypes } from "./datasetContracts";
import { typeChoices } from "./datasetMapping";

export function DatasetCreateForm({ types, busy, onCreate }: {
  readonly types: DatasetTypes; readonly busy: boolean; readonly onCreate: (dataset: CreateDataset) => void;
}) {
  const id = useId();
  const [name, setName] = useState("");
  const [kind, setKind] = useState<CreateDataset["kind"]>("object");
  const [typeKey, setTypeKey] = useState("");
  const choices = typeChoices(types, kind);
  const chosen = choices.find(item => JSON.stringify([item.id, item.version]) === typeKey);
  const ready = !busy && chosen !== undefined && name.trim() !== "";
  return (
    <form className="flex flex-col gap-4" onSubmit={event => {
      event.preventDefault();
      if (ready) onCreate({ name: name.trim(), kind, type_id: chosen.id, type_version: chosen.version });
    }}>
      <p className="text-sm text-muted-foreground">A dataset holds rows of one existing object type or relationship type.
        Approve object datasets before importing their relationships.</p>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`${id}-name`}>Dataset name</Label>
        <Input id={`${id}-name`} required maxLength={120} value={name} disabled={busy} placeholder="e.g. People v1"
          onChange={event => setName(event.target.value)} />
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`${id}-kind`}>Dataset kind</Label>
        <select id={`${id}-kind`} className={SELECT_CLASS} value={kind} disabled={busy} onChange={event => {
          setKind(datasetKindSchema.parse(event.target.value));
          setTypeKey("");
        }}>
          <option value="object">Objects</option>
          <option value="relationship">Relationships</option>
        </select>
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`${id}-type`}>Existing type</Label>
        <select id={`${id}-type`} className={SELECT_CLASS} value={typeKey} required disabled={busy}
          onChange={event => setTypeKey(event.target.value)}>
          <option value="">Choose an existing type</option>
          {choices.map(item => {
            const key = JSON.stringify([item.id, item.version]);
            return <option key={key} value={key}>{`${item.label} · v${item.version}`}</option>;
          })}
        </select>
      </div>
      <div className="flex justify-end">
        <Button type="submit" disabled={!ready}>Create dataset</Button>
      </div>
    </form>
  );
}
