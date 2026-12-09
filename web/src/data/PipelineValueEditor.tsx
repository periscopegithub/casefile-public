import { useId, useState } from "react";
import type { ReactNode } from "react";
import { z } from "zod";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { Input } from "../ui/input";
import { Label } from "../ui/label";
import type { PipelineFilterValue } from "./pipelineContracts";

export function Field({ label, children }: { readonly label: string; readonly children: (id: string) => ReactNode }) {
  const id = useId();
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      {children(id)}
    </div>
  );
}

const valueKindSchema = z.enum(["text", "number", "boolean", "null"]);
type ValueKind = z.infer<typeof valueKindSchema>;

export function PipelineValueEditor({ value, onChange }: {
  readonly value: PipelineFilterValue; readonly onChange: (value: PipelineFilterValue) => void;
}) {
  const initial: ValueKind = value === null ? "null" : typeof value === "string" ? "text"
    : typeof value === "number" ? "number" : "boolean";
  const [kind, setKind] = useState<ValueKind>(initial);
  const [draft, setDraft] = useState(typeof value === "string" ? value : JSON.stringify(value));
  const [error, setError] = useState("");
  function change(text: string) {
    setDraft(text); setError("");
    switch (kind) {
      case "text": onChange(text); return;
      case "null": onChange(null); return;
      case "boolean": onChange(text === "true"); return;
      case "number": {
        const parsed = z.number().finite().safeParse(text.trim() ? Number(text) : NaN);
        if (parsed.success) onChange(parsed.data); else setError("Enter a finite number.");
        return;
      }
      default: return kind satisfies never;
    }
  }
  return (
    <div className="grid grid-cols-3 gap-3">
      <Field label="Value type">{id => (
        <select id={id} className={SELECT_CLASS} value={kind} onChange={event => {
          const next = valueKindSchema.parse(event.target.value); setKind(next); setError("");
          const reset = next === "null" ? null : next === "boolean" ? false : next === "number" ? 0 : "";
          setDraft(typeof reset === "string" ? reset : JSON.stringify(reset)); onChange(reset);
        }}>{valueKindSchema.options.map(option => <option key={option} value={option}>{option}</option>)}</select>
      )}</Field>
      {kind === "boolean" ? <Field label="Comparison value">{id => (
        <select id={id} className={SELECT_CLASS} value={draft} onChange={event => change(event.target.value)}>
          <option value="false">false</option><option value="true">true</option>
        </select>
      )}</Field> : kind !== "null" && <Field label="Comparison value">{id => (
        <Input id={id} value={draft} required={kind !== "text"} aria-invalid={!!error}
          onChange={event => change(event.target.value)} ref={element => { element?.setCustomValidity(error); }} />
      )}</Field>}
      {error && <p role="alert" className="col-span-3 text-sm text-destructive">{error}</p>}
    </div>
  );
}
