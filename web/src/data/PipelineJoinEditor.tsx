import { SELECT_CLASS } from "../proposals/ParameterField";
import { Input } from "../ui/input";
import { joinModeSchema } from "./joinContracts";
import type { JoinStep, ReferenceSummary } from "./joinContracts";
import { JoinReferenceDetails } from "./JoinReferenceDetails";
import { Field } from "./PipelineValueEditor";

export function PipelineJoinEditor({ step, rawFields, references, onChange }: {
  readonly step: JoinStep; readonly rawFields: readonly string[]; readonly references: readonly ReferenceSummary[];
  readonly onChange: (step: JoinStep) => void;
}) {
  const selected = references.find(item => item.manifest.dataset_id === step.reference.dataset_id
    && item.manifest.revision_id === step.reference.revision_id);
  const selectionKey = (item: JoinStep["reference"]) => JSON.stringify([item.dataset_id, item.revision_id]);
  const fields = [...new Set([...(selected?.fields ?? []), ...Object.keys(step.outputs)])];
  return (
    <section aria-label="Join configuration" className="flex flex-col gap-3">
      <p className="text-sm text-muted-foreground">
        Match an original field to the reference dataset’s stable source ID using exact strings. Whitespace and capitals
        are preserved.
      </p>
      <div className="grid grid-cols-3 gap-3">
        <Field label="Primary raw key">{id => (
          <select id={id} className={SELECT_CLASS} value={step.field}
            onChange={event => onChange({ ...step, field: event.target.value })}>
            <option value="">Choose raw field</option>
            {step.field && !rawFields.includes(step.field) && <option value={step.field}>{step.field} (not an original field)</option>}
            {rawFields.map(field => <option key={field}>{field}</option>)}
          </select>
        )}</Field>
        <Field label="Approved reference revision">{id => (
          <select id={id} className={SELECT_CLASS} value={step.reference.revision_id ? selectionKey(step.reference) : ""}
            onChange={event => {
              const next = references.find(item => selectionKey(item.manifest) === event.target.value);
              onChange({ ...step,
                reference: next ? { dataset_id: next.manifest.dataset_id, revision_id: next.manifest.revision_id }
                  : { dataset_id: "", revision_id: "" },
                outputs: next ? Object.fromEntries(Object.entries(step.outputs).filter(([field]) => next.fields.includes(field))) : {} });
            }}>
            <option value="">Choose approved reference</option>
            {!selected && step.reference.revision_id && <option value={selectionKey(step.reference)}>
              {step.reference.dataset_id} · {step.reference.revision_id} (unavailable)
            </option>}
            {references.map(item => <option key={selectionKey(item.manifest)} value={selectionKey(item.manifest)}>
              {item.dataset_name} · revision {item.revision_number} · {item.row_count} rows
            </option>)}
          </select>
        )}</Field>
        <Field label="Join mode">{id => (
          <select id={id} className={SELECT_CLASS} value={step.mode}
            onChange={event => onChange({ ...step, mode: joinModeSchema.parse(event.target.value) })}>
            <option value="left">Left · keep unmatched rows</option><option value="inner">Inner · exclude unmatched rows</option>
          </select>
        )}</Field>
      </div>
      <p className="text-sm text-muted-foreground">
        Missing, null and empty keys are unmatched. Unmatched output fields remain missing; a matched null remains null.
      </p>
      {selected ? <>
        <p className="text-sm">Pinned to {selected.dataset_name}, revision {selected.revision_number}. Only that revision’s rows are used.</p>
        {selected.newer_revision_id && <p role="status" className="rounded-md border border-border bg-muted p-2 text-sm">
          A newer approved revision is available ({selected.newer_revision_id}). Select it explicitly and save a new recipe
          version to use it.
        </p>}
        <JoinReferenceDetails reference={selected.manifest} />
      </> : <p className="text-sm text-muted-foreground">
        {references.length ? "Select an approved reference to choose its output fields."
          : "No approved reference is available. Approve an object dataset before configuring the join."}
      </p>}
      {!!fields.length && <fieldset className="flex flex-col gap-3 rounded-md border border-border p-3">
        <legend className="px-1 text-sm font-medium">Reference fields → new derived fields</legend>
        <p className="text-sm text-muted-foreground">Select fields to bring into the primary rows. Every output needs a unique name.</p>
        {fields.map(field => {
          const included = Object.hasOwn(step.outputs, field);
          const available = selected?.fields.includes(field) ?? false;
          const label = field === "$display_name" ? "Display name ($display_name)" : field;
          return (
            <div className="grid grid-cols-2 items-end gap-3" key={field}>
              <label className="flex items-center gap-2 text-sm">
                <input type="checkbox" className="size-4 accent-primary" checked={included} disabled={!available && !included}
                  onChange={event => onChange({ ...step,
                    outputs: event.target.checked ? { ...step.outputs, [field]: "" }
                      : Object.fromEntries(Object.entries(step.outputs).filter(([key]) => key !== field)) })} />
                Include {label}{!available && " (unavailable in this revision)"}
              </label>
              {included && <Field label={`Derived output for ${label}`}>{id => (
                <Input id={id} value={step.outputs[field] ?? ""} required maxLength={200}
                  onChange={event => onChange({ ...step, outputs: { ...step.outputs, [field]: event.target.value } })} />
              )}</Field>}
            </div>
          );
        })}
      </fieldset>}
    </section>
  );
}
