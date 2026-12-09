import { useState } from "react";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { Field } from "./PipelineValueEditor";

export function PipelineLookupEditor({ values, onChange }: {
  readonly values: Readonly<Record<string, string>>; readonly onChange: (values: Record<string, string>) => void;
}) {
  const [key, setKey] = useState("");
  const [replacement, setReplacement] = useState("");
  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm text-muted-foreground">
        Match text exactly. Add a replacement for every input text value; an unmatched value blocks preview.
      </p>
      {Object.entries(values).map(([from, to]) => (
        <div className="flex items-center gap-3" key={from}>
          <span className="text-sm">
            <code className="font-mono text-xs">{JSON.stringify(from)}</code> → <code className="font-mono text-xs">{JSON.stringify(to)}</code>
          </span>
          <Button type="button" variant="outline" size="sm" aria-label={`Remove lookup ${from}`}
            onClick={() => onChange(Object.fromEntries(Object.entries(values).filter(([item]) => item !== from)))}>
            Remove pair
          </Button>
        </div>
      ))}
      <div className="grid grid-cols-2 gap-3">
        <Field label="Match text">{id => <Input id={id} value={key} onChange={event => setKey(event.target.value)} />}</Field>
        <Field label="Replacement text">{id => (
          <Input id={id} value={replacement} onChange={event => setReplacement(event.target.value)} />
        )}</Field>
      </div>
      <div>
        <Button type="button" variant="outline" size="sm"
          onClick={() => { onChange({ ...values, [key]: replacement }); setKey(""); setReplacement(""); }}>
          Add / replace pair
        </Button>
      </div>
    </div>
  );
}
