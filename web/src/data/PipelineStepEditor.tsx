import { useState } from "react";
import { z } from "zod";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import type { ReferenceSummary } from "./joinContracts";
import type { PipelineStep } from "./pipelineContracts";
import { PipelineJoinEditor } from "./PipelineJoinEditor";
import { PipelineLookupEditor } from "./PipelineLookupEditor";
import { Field, PipelineValueEditor } from "./PipelineValueEditor";

const modeSchema = z.enum(["keep", "exclude"]);
const predicateSchema = z.enum(["equals", "in", "missing", "null"]);
const GRID = "grid grid-cols-3 gap-3";

export function PipelineStepEditor({ step, fields, rawFields = fields, references = [], onChange }: {
  readonly step: PipelineStep; readonly fields: readonly string[]; readonly onChange: (step: PipelineStep) => void;
  readonly rawFields?: readonly string[]; readonly references?: readonly ReferenceSummary[];
}) {
  const [valueEpoch, setValueEpoch] = useState(0);
  const fieldOptions = (value: string) => <>
    <option value="">Choose input field</option>
    {value && !fields.includes(value) && <option value={value}>{value} (unavailable at this step)</option>}
    {fields.map(field => <option key={field}>{field}</option>)}
  </>;
  const input = "field" in step ? <Field label="Input field">{id => (
    <select id={id} className={SELECT_CLASS} value={step.field} onChange={event => onChange({ ...step, field: event.target.value })}>
      {fieldOptions(step.field)}
    </select>
  )}</Field> : null;
  const output = "output" in step ? <Field label="New output field">{id => (
    <Input id={id} value={step.output} required maxLength={200} onChange={event => onChange({ ...step, output: event.target.value })} />
  )}</Field> : null;
  switch (step.op) {
    case "join": return <PipelineJoinEditor step={step} rawFields={rawFields} references={references} onChange={onChange} />;
    case "trim": case "uppercase": case "lowercase": return <div className={GRID}>{input}{output}</div>;
    case "lookup": return <div className="flex flex-col gap-3">
      <div className={GRID}>{input}{output}</div>
      <PipelineLookupEditor values={step.values} onChange={values => onChange({ ...step, values })} />
    </div>;
    case "concat": return <div className="flex flex-col gap-3">
      <p className="text-sm text-muted-foreground">Fields join in the order below. Use Add field to include another value.</p>
      {step.fields.map((field, index) => <div className="flex items-end gap-3" key={index}>
        <Field label={`Input ${index + 1}`}>{id => (
          <select id={id} className={SELECT_CLASS} value={field} onChange={event => onChange({ ...step,
            fields: step.fields.map((item, position) => position === index ? event.target.value : item) })}>
            {fieldOptions(field)}
          </select>
        )}</Field>
        <Button type="button" variant="outline" size="sm" disabled={step.fields.length <= 1}
          onClick={() => onChange({ ...step, fields: step.fields.filter((_, position) => position !== index) })}>
          Remove input {index + 1}
        </Button>
      </div>)}
      <div>
        <Button type="button" variant="outline" size="sm" disabled={step.fields.length >= 100}
          onClick={() => onChange({ ...step, fields: [...step.fields, fields[0] ?? ""] })}>Add field</Button>
      </div>
      <div className={GRID}>
        <Field label="Separator">{id => (
          <Input id={id} value={step.separator} onChange={event => onChange({ ...step, separator: event.target.value })} />
        )}</Field>
        {output}
      </div>
    </div>;
    case "filter": return <div className="flex flex-col gap-3">
      <div className={GRID}>
        {input}
        <Field label="Matching rows">{id => (
          <select id={id} className={SELECT_CLASS} value={step.mode}
            onChange={event => onChange({ ...step, mode: modeSchema.parse(event.target.value) })}>
            <option value="keep">Keep</option><option value="exclude">Exclude</option>
          </select>
        )}</Field>
        <Field label="Condition">{id => (
          <select id={id} className={SELECT_CLASS} value={step.predicate}
            onChange={event => onChange({ ...step, predicate: predicateSchema.parse(event.target.value), value: null, values: [] })}>
            <option value="equals">Equals a typed value</option><option value="in">Is one of these typed values</option>
            <option value="missing">Field is missing</option><option value="null">Value is null</option>
          </select>
        )}</Field>
      </div>
      <p className="text-sm text-muted-foreground">
        Comparisons preserve types: text “1” differs from number 1. Missing and null are separate conditions.
      </p>
      {step.predicate === "equals" && <PipelineValueEditor key={step.predicate} value={step.value}
        onChange={value => onChange({ ...step, value })} />}
      {step.predicate === "in" && <div className="flex flex-col gap-3">
        {step.values.map((value, index) => <div key={`${valueEpoch}-${index}`} className="flex flex-col gap-2">
          <PipelineValueEditor value={value} onChange={next => onChange({ ...step,
            values: step.values.map((item, position) => position === index ? next : item) })} />
          <div>
            <Button type="button" variant="outline" size="sm" onClick={() => {
              setValueEpoch(current => current + 1);
              onChange({ ...step, values: step.values.filter((_, position) => position !== index) });
            }}>Remove value {index + 1}</Button>
          </div>
        </div>)}
        <div>
          <Button type="button" variant="outline" size="sm"
            onClick={() => onChange({ ...step, values: [...step.values, ""] })}>Add comparison value</Button>
        </div>
      </div>}
    </div>;
    default: return step satisfies never;
  }
}
