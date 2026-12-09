import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import { z } from "zod";
import { cn } from "../lib/utils";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { CARDINALITY_LABELS, entriesOf, GROUPS, STATUS_LABELS } from "../typeContracts";
import type { TypeEntry, TypeKind, TypeRegistry, TypeStatus } from "../typeContracts";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { Textarea } from "../ui/textarea";
import { JsonDetails } from "./DefinitionView";
import { fieldId, resolvePath, slug } from "./fieldPaths";
import { ProposeFooter } from "./ProposeFooter";
import type { Located } from "./ProposeFooter";
import { schemaOf, TypeSchemaGraph } from "./TypeSchemaGraph";
import {
  definitionFrom, draftFrom, KINDS, knownPaths, localProblems, missing, RANGE_BASES, valueTypeOptions,
} from "./typeDraft";
import type { Draft, Pair, Row } from "./typeDraft";

const CHECKBOX = "size-4 accent-primary";
const LABEL = "text-sm font-medium";
const FIELDSET = "flex flex-col gap-3 rounded-md border border-border p-3";

type EditorProps = {
  readonly registry: TypeRegistry; readonly onCancel: () => void; readonly onSent: () => void;
};

function Field({ id, label, children, note }: {
  readonly id: string; readonly label: string; readonly children: ReactNode; readonly note: ReactNode;
}) {
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <label htmlFor={id} className={LABEL}>{label}</label>
      {children}
      {note}
    </div>
  );
}

export function TypeEditor({ registry, kind, entry, onCancel, onSent }: EditorProps & {
  readonly kind: TypeKind; readonly entry: TypeEntry | null;
}) {
  const group = GROUPS.find(item => item.kind === kind) ?? GROUPS[0];
  const [draft, setDraft] = useState<Draft>(() => draftFrom(entry));
  const [problem, setProblem] = useState<Located | null>(null);
  const [tag, setTag] = useState("");
  const isNew = entry === null;
  const version = (entry?.latest_version ?? 0) + 1;
  const typeId = entry?.id ?? draft.id;
  const definition = definitionFrom(kind, draft, typeId, version);
  const known = knownPaths(kind, draft, isNew);
  const local = localProblems(kind, draft, registry, isNew);
  useEffect(() => { if (problem) document.getElementById(fieldId(problem.path))?.focus(); }, [problem]);
  const update = (change: Partial<Draft>) => setDraft(current => ({ ...current, ...change }));
  const updateRow = (index: number, change: Partial<Row>) => setDraft(current => ({ ...current,
    properties: current.properties.map((row, at) => at === index ? { ...row, ...change } : row) }));
  const updatePair = (index: number, change: Partial<Pair>) => setDraft(current => ({ ...current,
    allowed_pairs: current.allowed_pairs.map((pair, at) => at === index ? { ...pair, ...change } : pair) }));
  const messageFor = (path: string) => problem?.path === path ? problem.message : local.get(path);
  const described = (path: string) => messageFor(path)
    ? { id: fieldId(path), "aria-invalid": true, "aria-describedby": `${fieldId(path)}-error` } : { id: fieldId(path) };
  const note = (path: string): ReactNode => {
    const message = messageFor(path);
    return message ? <small className="text-xs text-destructive" id={`${fieldId(path)}-error`}>{message}</small> : null;
  };
  const objectChoices = (current: string) => entriesOf(registry, "object")
    .filter(item => item.status !== "deprecated" || item.id === current)
    .map(item => <option key={item.id} value={item.id}>{item.label}</option>);
  const addTag = () => {
    const value = tag.trim();
    if (value && !draft.enum_values.includes(value)) update({ enum_values: [...draft.enum_values, value] });
    setTag("");
  };
  const graphed = kind === "object" || kind === "link";
  return (
    <form className="flex flex-col gap-4" aria-label={isNew ? `New ${group.noun}` : `New version of ${entry.label}`}
      onSubmit={event => event.preventDefault()}>
      <h3 className="text-base font-semibold">{isNew ? `New ${group.noun}` : `Propose ${entry.label} v${version}`}</h3>
      <div className="grid grid-cols-2 gap-3">
        {isNew && <Field id={fieldId("id")} label="Id" note={note("id")}>
          <Input {...described("id")} value={draft.id} maxLength={60} placeholder="from the label"
            onChange={event => update({ id: event.target.value, idEdited: true })} />
        </Field>}
        <Field id={fieldId("label")} label="Label" note={note("label")}>
          <Input {...described("label")} value={draft.label} maxLength={120} onChange={event => update({
            label: event.target.value, ...(isNew && !draft.idEdited ? { id: slug(event.target.value, 60) } : {}) })} />
        </Field>
        <div className="col-span-2">
          <Field id={fieldId("description")} label="Description" note={note("description")}>
            <Textarea {...described("description")} value={draft.description} maxLength={1000}
              onChange={event => update({ description: event.target.value })} />
          </Field>
        </div>
      </div>
      {kind === "value" && <div className="grid grid-cols-2 gap-3">
        <Field id={fieldId("base")} label="Base kind" note={note("base")}>
          {isNew ? <select {...described("base")} className={SELECT_CLASS} value={draft.base}
            onChange={event => update({ base: z.enum(KINDS).parse(event.target.value) })}>
            {KINDS.map(item => <option key={item} value={item}>{item}</option>)}</select>
            : <Input {...described("base")} readOnly value={draft.base} />}
        </Field>
        {draft.base === "text" && <>
          <fieldset className={cn(FIELDSET, "col-span-2")}>
            <legend className="px-1 text-sm font-medium">Allowed values</legend>
            {draft.enum_values.length > 0 && <ul className="flex flex-wrap gap-2">{draft.enum_values.map(value =>
              <li className="flex items-center gap-1 rounded-full border border-border px-2 py-0.5 text-xs" key={value}>
                {value}
                <button type="button" className="text-muted-foreground hover:text-foreground" aria-label={`Remove ${value}`}
                  onClick={() => update({ enum_values: draft.enum_values.filter(item => item !== value) })}>×</button>
              </li>)}</ul>}
            <Field id={fieldId("enum_values")} label="Add a value" note={note("enum_values")}>
              <Input {...described("enum_values")} value={tag} maxLength={200} onChange={event => setTag(event.target.value)}
                onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); addTag(); } }} />
            </Field>
            <div><Button type="button" variant="outline" disabled={!tag.trim()} onClick={addTag}>Add value</Button></div>
          </fieldset>
          <Field id={fieldId("pattern")} label="Pattern" note={note("pattern")}>
            <Input {...described("pattern")} value={draft.pattern} maxLength={200} placeholder="e.g. ^[A-Z]{3}$"
              onChange={event => update({ pattern: event.target.value })} />
          </Field>
          <Field id={fieldId("min_length")} label="Minimum length" note={note("min_length")}>
            <Input {...described("min_length")} type="number" min={0} value={draft.min_length}
              onChange={event => update({ min_length: event.target.value })} />
          </Field>
          <Field id={fieldId("max_length")} label="Maximum length" note={note("max_length")}>
            <Input {...described("max_length")} type="number" min={0} value={draft.max_length}
              onChange={event => update({ max_length: event.target.value })} />
          </Field>
        </>}
        {RANGE_BASES.has(draft.base) && (["minimum", "maximum"] as const).map(facet =>
          <Field key={facet} id={fieldId(facet)} label={facet === "minimum" ? "Minimum" : "Maximum"} note={note(facet)}>
            <Input {...described(facet)} value={draft[facet]}
              type={draft.base === "date" ? "date" : draft.base === "timestamp" ? "text" : "number"}
              placeholder={draft.base === "timestamp" ? "2026-01-01T00:00:00Z" : undefined}
              onChange={event => update({ [facet]: event.target.value })} />
          </Field>)}
        {(draft.base === "integer" || draft.base === "number") && <Field id={fieldId("unit")} label="Unit" note={note("unit")}>
          <Input {...described("unit")} value={draft.unit} maxLength={40} placeholder="e.g. crates"
            onChange={event => update({ unit: event.target.value })} />
        </Field>}
      </div>}
      {kind === "link" && <>
        <div className="grid grid-cols-2 gap-3">
          <Field id={fieldId("source_label")} label="Source label" note={note("source_label")}>
            <Input {...described("source_label")} value={draft.source_label} maxLength={120} placeholder="e.g. ships"
              onChange={event => update({ source_label: event.target.value })} />
          </Field>
          <Field id={fieldId("target_label")} label="Target label" note={note("target_label")}>
            <Input {...described("target_label")} value={draft.target_label} maxLength={120} placeholder="e.g. shipped by"
              onChange={event => update({ target_label: event.target.value })} />
          </Field>
          <Field id={fieldId("cardinality")} label="Cardinality" note={note("cardinality")}>
            <select {...described("cardinality")} className={SELECT_CLASS} value={draft.cardinality}
              onChange={event => update({ cardinality: z.enum(["many_to_many", "one_to_many", "many_to_one", "one_to_one"])
                .parse(event.target.value) })}>
              {Object.entries(CARDINALITY_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </Field>
          <div className="flex flex-col gap-1 self-end">
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" className={CHECKBOX} {...described("directional")} checked={draft.directional}
                disabled={!isNew} onChange={event => update({ directional: event.target.checked })} />
              Directional{isNew ? "" : " (fixed once a link type exists)"}
            </label>
            {note("directional")}
          </div>
        </div>
        <fieldset className={FIELDSET} id={fieldId("allowed_pairs")} tabIndex={-1}>
          <legend className="px-1 text-sm font-medium">Allowed pairs</legend>
          {note("allowed_pairs")}
          {draft.allowed_pairs.map((pair, index) => <div className="flex items-end gap-3" key={pair.key}>
            {(["source", "target"] as const).map(side => {
              const path = `allowed_pairs.${index}.${side}`;
              return <Field key={side} id={fieldId(path)} label={side === "source" ? `Source ${index + 1}` : `Target ${index + 1}`}
                note={note(path)}>
                <select {...described(path)} className={SELECT_CLASS} value={pair[side]}
                  onChange={event => updatePair(index, { [side]: event.target.value })}>
                  <option value="">Choose object type</option>{objectChoices(pair[side])}</select>
              </Field>;
            })}
            <Button type="button" variant="outline" aria-label={`Remove pair ${index + 1}`}
              onClick={() => update({ allowed_pairs: draft.allowed_pairs.filter((_, at) => at !== index) })}>Remove</Button>
          </div>)}
          <div><Button type="button" variant="outline" onClick={() => update({ allowed_pairs: [...draft.allowed_pairs,
            { key: crypto.randomUUID(), source: "", target: "" }] })}>Add pair</Button></div>
        </fieldset>
      </>}
      {kind === "object" && <fieldset className={FIELDSET} id={fieldId("implements")} tabIndex={-1}>
        <legend className="px-1 text-sm font-medium">Implements</legend>
        {note("implements")}
        {!entriesOf(registry, "interface").length && <p className="text-sm text-muted-foreground">No interfaces are defined yet.</p>}
        {entriesOf(registry, "interface").flatMap(item => item.versions.map(itemVersion => {
          const at = draft.implements.findIndex(ref => ref.id === item.id && ref.version === itemVersion);
          const path = `implements.${at}`;
          return <div className="flex flex-col gap-1" key={`${item.id}@${itemVersion}`}>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" className={CHECKBOX}
                {...(at >= 0 ? described(path) : { id: `type-implements-${item.id}-${itemVersion}` })} checked={at >= 0}
                onChange={event => update({ implements: event.target.checked
                  ? [...draft.implements, { id: item.id, version: itemVersion }]
                  : draft.implements.filter((_, index) => index !== at) })} />
              {item.label} · v{itemVersion}
            </label>
            {at >= 0 && note(path)}
          </div>;
        }))}
      </fieldset>}
      {kind !== "value" && <section className="flex flex-col gap-3" id={fieldId("properties")} tabIndex={-1}
        aria-label="Properties">
        <h4 className="text-sm font-semibold">Properties</h4>{note("properties")}
        {draft.properties.map((row, index) => {
          const path = `properties.${index}`;
          const options = valueTypeOptions(registry, row.kind, row.value_type);
          return <fieldset className={cn(FIELDSET, "grid grid-cols-2", row.deprecated && "opacity-70")} key={row.key}>
            <legend className="px-1 text-sm font-medium">{row.existing ? `Property ${row.name}` : "New property"}</legend>
            <Field id={fieldId(`${path}.name`)} label="Name" note={note(`${path}.name`)}>
              <Input {...described(`${path}.name`)} value={row.name} readOnly={row.existing} maxLength={40}
                placeholder="from the label" onChange={event => updateRow(index, { name: event.target.value, named: true })} />
            </Field>
            <Field id={fieldId(`${path}.label`)} label="Label" note={note(`${path}.label`)}>
              <Input {...described(`${path}.label`)} value={row.label} maxLength={200} autoFocus={!row.existing && !row.label}
                onChange={event => updateRow(index, { label: event.target.value,
                  ...(!row.existing && !row.named ? { name: slug(event.target.value) } : {}) })} />
            </Field>
            <Field id={fieldId(`${path}.kind`)} label="Kind" note={note(`${path}.kind`)}>
              {row.existing ? <Input {...described(`${path}.kind`)} readOnly value={row.kind} />
                : <select {...described(`${path}.kind`)} className={SELECT_CLASS} value={row.kind}
                  onChange={event => updateRow(index, { kind: event.target.value,
                    value_type: valueTypeOptions(registry, event.target.value, null)
                      .some(option => option.ref.id === row.value_type?.id) ? row.value_type : null })}>
                  {KINDS.map(item => <option key={item} value={item}>{item}</option>)}</select>}
            </Field>
            {kind !== "interface" && <Field id={fieldId(`${path}.value_type`)} label="Value type" note={note(`${path}.value_type`)}>
              <select {...described(`${path}.value_type`)} className={SELECT_CLASS}
                value={row.value_type ? `${row.value_type.id}@${row.value_type.version}` : ""}
                onChange={event => updateRow(index, {
                  value_type: options.find(option => option.value === event.target.value)?.ref ?? null })}>
                <option value="">None</option>
                {options.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
              </select>
            </Field>}
            <div className="flex flex-wrap items-center gap-4">
              <label className="flex items-center gap-2 text-sm">
                <input type="checkbox" className={CHECKBOX} {...described(`${path}.nullable`)} checked={row.nullable}
                  onChange={event => updateRow(index, { nullable: event.target.checked })} />Nullable
              </label>
              {note(`${path}.nullable`)}
              {kind !== "interface" && row.existing && <label className="flex items-center gap-2 text-sm">
                <input type="checkbox" className={CHECKBOX} {...described(`${path}.deprecated`)} checked={row.deprecated}
                  onChange={event => updateRow(index, { deprecated: event.target.checked })} />Deprecated
              </label>}
              {kind !== "interface" && row.existing && note(`${path}.deprecated`)}
              {!row.existing && <Button type="button" variant="outline" aria-label={`Remove ${row.name || "new property"}`}
                onClick={() => update({ properties: draft.properties.filter((_, at) => at !== index) })}>Remove</Button>}
            </div>
          </fieldset>;
        })}
        <div><Button type="button" variant="outline" onClick={() => update({ properties: [...draft.properties, {
          key: crypto.randomUUID(), existing: false, named: false, name: "", label: "", kind: "text", nullable: false,
          description: "", value_type: null, deprecated: false }] })}>Add property</Button></div>
      </section>}
      {graphed && <TypeSchemaGraph {...schemaOf(registry, { kind, id: typeId, definition, base: entry?.definition ?? null })} />}
      <JsonDetails value={definition} />
      <ProposeFooter title={isNew ? `Add ${group.noun} ${draft.label.trim() || typeId}` : `Change ${entry.label} to v${version}`}
        subject={{ kind, label: draft.label || typeId, version, isNew }}
        blocked={missing(kind, draft) || (local.size ? "Fix the highlighted fields." : "")}
        request={reason => ({ subject: group.subject, type_kind: kind, type_id: typeId,
          base_version: entry?.latest_version ?? 0, definition, status: null, reason })}
        onLocated={located => {
          const path = located ? resolvePath(located.path, known) : "";
          setProblem(located && path ? { path, message: located.message } : null);
          return Boolean(path);
        }} onCancel={onCancel} onSent={onSent} />
    </form>
  );
}

const STATUSES = ["experimental", "active", "deprecated"] as const;

export function StatusEditor({ entry, registry, onCancel, onSent }: EditorProps & { readonly entry: TypeEntry }) {
  const choices = STATUSES.filter(status => status !== entry.status
    && !(entry.status === "deprecated" && status === "experimental"));
  const [status, setStatus] = useState<TypeStatus>(choices[choices.length - 1] ?? "deprecated");
  const verb = status === "deprecated" ? "Deprecate" : `Mark ${STATUS_LABELS[status].toLowerCase()}:`;
  const graphed = entry.kind === "object" || entry.kind === "link";
  return (
    <form className="flex flex-col gap-4" aria-label={`Status of ${entry.label}`} onSubmit={event => event.preventDefault()}>
      <h3 className="text-base font-semibold">Change the status of {entry.label}</h3>
      <p className="text-sm">Now {STATUS_LABELS[entry.status]}. Deprecated types stay readable, but new records and forms stop
        offering them.</p>
      <div className="max-w-sm">
        <Field id="type-new-status" label="New status" note={null}>
          <select id="type-new-status" className={SELECT_CLASS} value={status}
            onChange={event => setStatus(z.enum(STATUSES).parse(event.target.value))}>
            {choices.map(item => <option key={item} value={item}>{STATUS_LABELS[entry.status]} → {STATUS_LABELS[item]}</option>)}
          </select>
        </Field>
      </div>
      {graphed && <TypeSchemaGraph {...schemaOf(registry,
        { kind: entry.kind, id: entry.id, definition: null, base: entry.definition, status })} />}
      <ProposeFooter title={`${verb} ${entry.label}`} blocked=""
        subject={{ kind: entry.kind, label: entry.label, version: entry.latest_version, isNew: false, status }}
        request={reason => ({ subject: "status", type_kind: entry.kind, type_id: entry.id,
          base_version: entry.latest_version, definition: null, status, reason })}
        onLocated={() => false} onCancel={onCancel} onSent={onSent} />
    </form>
  );
}
