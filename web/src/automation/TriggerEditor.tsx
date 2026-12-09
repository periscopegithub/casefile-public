import { useRef, useState } from "react";
import type { ReactNode } from "react";
import { z } from "zod";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { OPERATOR_LABELS, operatorsFor } from "../objectSetContracts";
import type { FilterOp, PropertyKind } from "../objectSetContracts";
import type { ActionTypeEntry } from "../proposals/proposalContracts";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { slug } from "../schema/fieldPaths";
import { entriesOf } from "../typeContracts";
import type { TypeRegistry } from "../typeContracts";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { Textarea } from "../ui/textarea";
import type { TriggerDefinition, TriggerEntry } from "./triggerContracts";
import {
  CHOICE_LABELS, CONDITIONS, MAX_WATCHED, actionOf, bindingChoices, bindingHint, defaultBindings, definitionFrom, draftFrom,
  effectActions, fieldId, knownPaths, linkTypesFor, localProblems, locate, propertiesOf, toDraft,
} from "./triggerDraft";
import type { Binding, FilterDraft, TriggerDraft } from "./triggerDraft";
import { saveTrigger } from "./triggerRequests";

const locatedSchema = z.object({ detail: z.object({ path: z.string(), message: z.string() }) });
const LABEL_CLASS = "text-sm font-medium";
const FIELDSET_CLASS = "flex flex-col gap-3 rounded-lg border border-border p-3";
const LEGEND_CLASS = "px-1 text-sm font-semibold";
const CHOICE_CLASS = "flex items-center gap-2 text-sm";
export const LINKED_NOTE = "Saving keeps only the linked records you can open.";

function inputType(kind: string): string {
  return kind === "date" ? "date" : kind === "integer" || kind === "number" ? "number" : "text";
}

function unprocessable(cause: unknown): Response | null {
  if (typeof cause !== "object" || cause === null || !("response" in cause)) return null;
  const { response } = cause;
  return response instanceof Response && response.status === 422 ? response : null;
}

function Field({ id, label, children }: { readonly id: string; readonly label: string; readonly children: ReactNode }) {
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className={LABEL_CLASS}>{label}</label>
      {children}
    </div>
  );
}

export function TriggerEditor({ entry, registry, actionTypes, onCancel, onSaved }: {
  readonly entry: TriggerEntry | null; readonly registry: TypeRegistry | null;
  readonly actionTypes: readonly ActionTypeEntry[]; readonly onCancel: () => void;
  readonly onSaved: (definition: TriggerDefinition) => void;
}) {
  const api = useApi();
  const [draft, setDraft] = useState<TriggerDraft>(() => draftFrom(entry));
  const [problem, setProblem] = useState<{ readonly path: string; readonly message: string } | null>(null);
  const [tried, setTried] = useState(false);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const attempt = useRef({ key: "", id: "" });
  const isNew = entry === null;
  const id = entry?.definition.id ?? (draft.idEdited ? draft.id : slug(draft.label, 60));
  const version = (entry?.latest_version ?? 0) + 1;
  const link = draft.condition === "link_created";
  const actions = effectActions(actionTypes);
  const action = actionOf(actionTypes, draft.action);
  const parameters = action?.parameters ?? [];
  const properties = propertiesOf(registry, draft.type);
  const linkTypes = linkTypesFor(registry, draft.type);
  const local = localProblems(draft, registry, actionTypes, isNew);
  const known = knownPaths(draft, parameters, isNew);
  const update = (change: Partial<TriggerDraft>) => { setProblem(null); setDraft(current => ({ ...current, ...change })); };
  const updateFilter = (index: number, change: Partial<FilterDraft>) =>
    update({ filters: draft.filters.map((filter, at) => at === index ? { ...filter, ...change } : filter) });
  const messageFor = (path: string) => problem?.path === path ? problem.message
    : tried || path.startsWith("effect.parameters.") ? local.get(path) : undefined;
  const described = (path: string) => messageFor(path)
    ? { id: fieldId(path), "aria-invalid": true, "aria-describedby": `${fieldId(path)}-error` } : { id: fieldId(path) };
  const note = (path: string): ReactNode => {
    const text = messageFor(path);
    return text ? <small className="text-xs text-destructive" id={`${fieldId(path)}-error`}>{text}</small> : null;
  };
  const focus = (path: string) => document.getElementById(fieldId(path))?.focus();

  async function save() {
    setTried(true); setMessage(""); setProblem(null);
    const first = [...local.keys()][0];
    if (first) { focus(first); return; }
    const definition = definitionFrom(draft, id, version, registry);
    const key = JSON.stringify(definition);
    if (attempt.current.key !== key) attempt.current = { key, id: crypto.randomUUID() };
    setBusy(true);
    try {
      onSaved(await saveTrigger(api, id, attempt.current.id, definition));
    } catch (cause: unknown) {
      const response = unprocessable(cause);
      const raw: unknown = response ? await response.clone().json().catch(() => null) : null;
      const located = locatedSchema.safeParse(raw);
      const path = located.success ? locate(located.data.detail.path.replace(/^definition\.?/, ""), known) : "";
      if (located.success && path) { setProblem({ path, message: located.data.detail.message }); setTimeout(() => focus(path)); }
      else setMessage(located.success ? located.data.detail.message : await errorMessage(cause));
    } finally { setBusy(false); }
  }

  return (
    <form aria-label={isNew ? "New trigger" : `New version of ${entry.definition.label}`}
      className="flex flex-col gap-4 rounded-xl border border-border bg-card p-4 text-card-foreground"
      onSubmit={event => { event.preventDefault(); void save(); }}>
      <h3 className="text-base font-semibold">{isNew ? "New trigger" : `New version ${version} of ${entry.definition.label}`}</h3>
      {message && <p role="alert" className="text-sm text-destructive">{message}</p>}
      {draft.kept.linked_to.length > 0 && <p className="text-sm text-muted-foreground">{LINKED_NOTE}</p>}
      <Field id={fieldId("label")} label="Label">
        <Input {...described("label")} value={draft.label} maxLength={80} onChange={event => update({ label: event.target.value })} />
        {note("label")}
      </Field>
      {isNew
        ? <Field id={fieldId("id")} label="Id">
          <Input {...described("id")} className="font-mono" value={id} maxLength={60}
            onChange={event => update({ id: event.target.value, idEdited: true })} />
          {note("id")}
        </Field>
        : <p className="text-sm text-muted-foreground">Id <span className="font-mono">{id}</span></p>}
      <Field id={fieldId("description")} label="Description">
        <Textarea {...described("description")} value={draft.description} maxLength={500}
          onChange={event => update({ description: event.target.value })} />
        {note("description")}
      </Field>
      <fieldset className={FIELDSET_CLASS}>
        <legend className={LEGEND_CLASS}>Watch</legend>
        <Field id={fieldId("watch.types.0")} label="Object type">
          <select {...described("watch.types.0")} className={SELECT_CLASS} value={draft.type} onChange={event => {
            const type = event.target.value;
            update({ type, filters: [], properties: [], linkType: "", bindings: defaultBindings(actionTypes, draft.action, type, link) });
          }}>
            <option value="">Choose a type</option>
            {entriesOf(registry, "object").filter(item => item.status !== "deprecated" || item.id === draft.type)
              .map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
          </select>
          {note("watch.types.0")}
        </Field>
        {draft.filters.map((filter, index) => {
          const path = `watch.filters.${index}`;
          const kind = (properties.find(property => property.name === filter.property)?.kind ?? "text") as PropertyKind;
          return (
            <div key={filter.key} className="flex flex-wrap items-end gap-3">
              <Field id={fieldId(`${path}.property`)} label="Property">
                <select {...described(`${path}.property`)} className={SELECT_CLASS} aria-label={`Filter ${index + 1} property`}
                  value={filter.property} onChange={event => {
                    const next = event.target.value;
                    const nextKind = (properties.find(property => property.name === next)?.kind ?? "text") as PropertyKind;
                    updateFilter(index, { property: next, op: operatorsFor(nextKind)[0] ?? "missing", first: "", second: "" });
                  }}>
                  <option value="">Choose property</option>
                  {properties.map(property => <option key={property.name} value={property.name}>{property.label}</option>)}
                </select>
                {note(`${path}.property`)}
              </Field>
              <Field id={fieldId(`${path}.op`)} label="Condition">
                <select {...described(`${path}.op`)} className={SELECT_CLASS} aria-label={`Filter ${index + 1} condition`}
                  value={filter.op} disabled={!filter.property}
                  onChange={event => updateFilter(index, { op: event.target.value as FilterOp })}>
                  {(filter.property ? operatorsFor(kind) : []).map(op => <option key={op} value={op}>{OPERATOR_LABELS[op]}</option>)}
                </select>
                {note(`${path}.op`)}
              </Field>
              {filter.property && filter.op !== "missing" && (kind === "boolean"
                ? <Field id={fieldId(`${path}.value`)} label="Value">
                  <select {...described(`${path}.value`)} className={SELECT_CLASS} value={filter.first || "true"}
                    onChange={event => updateFilter(index, { first: event.target.value })}>
                    <option value="true">true</option><option value="false">false</option>
                  </select>
                  {note(`${path}.value`)}
                </Field>
                : <Field id={fieldId(`${path}.value`)}
                  label={filter.op === "range" ? "From" : filter.op === "in" ? "Values (comma-separated)" : "Value"}>
                  <Input {...described(`${path}.value`)} aria-label={`Filter ${index + 1} ${filter.op === "range" ? "from" : "value"}`}
                    type={filter.op === "in" ? "text" : inputType(kind)} value={filter.first}
                    onChange={event => updateFilter(index, { first: event.target.value })} />
                  {note(`${path}.value`)}
                </Field>)}
              {filter.property && filter.op === "range" && <Field id={fieldId(`${path}.lte`)} label="To">
                <Input {...described(`${path}.lte`)} aria-label={`Filter ${index + 1} to`} type={inputType(kind)}
                  value={filter.second} onChange={event => updateFilter(index, { second: event.target.value })} />
                {note(`${path}.lte`)}
              </Field>}
              <Button type="button" variant="outline" aria-label={`Remove filter ${index + 1}`}
                onClick={() => update({ filters: draft.filters.filter((_, at) => at !== index) })}>Remove</Button>
            </div>
          );
        })}
        <div>
          <Button type="button" variant="outline" disabled={!draft.type || draft.filters.length >= 10}
            onClick={() => update({ filters: [...draft.filters, toDraft({ property: "", op: "equals" })] })}>Add filter</Button>
        </div>
      </fieldset>
      <fieldset id={fieldId("condition.kind")} tabIndex={-1} className={FIELDSET_CLASS}
        aria-describedby={messageFor("condition.kind") ? `${fieldId("condition.kind")}-error` : undefined}>
        <legend className={LEGEND_CLASS}>When a record</legend>
        {note("condition.kind")}
        {CONDITIONS.map(item => (
          <label key={item.kind} className={CHOICE_CLASS}>
            <input type="radio" className="size-4 accent-primary" name="trigger-condition" value={item.kind}
              checked={draft.condition === item.kind}
              onChange={() => update({ condition: item.kind,
                bindings: defaultBindings(actionTypes, draft.action, draft.type, item.kind === "link_created") })} />
            {item.label}
          </label>
        ))}
        {draft.condition === "property_changed" && <fieldset id={fieldId("condition.properties")} tabIndex={-1}
          className={FIELDSET_CLASS}>
          <legend className={LEGEND_CLASS}>{`Choose up to ${MAX_WATCHED} properties`}</legend>
          {note("condition.properties")}
          {!properties.length && <p className="text-sm text-muted-foreground">Choose an object type first.</p>}
          {properties.map(property => {
            const checked = draft.properties.includes(property.name);
            return (
              <label key={property.name} className={CHOICE_CLASS}>
                <input type="checkbox" className="size-4 accent-primary" value={property.name} checked={checked}
                  disabled={!checked && draft.properties.length >= MAX_WATCHED}
                  onChange={() => update({ properties: checked ? draft.properties.filter(name => name !== property.name)
                    : [...draft.properties, property.name] })} />
                {property.label}
              </label>
            );
          })}
        </fieldset>}
        {link && <Field id={fieldId("condition.link_type")} label="Link type">
          <select {...described("condition.link_type")} className={SELECT_CLASS} value={draft.linkType}
            onChange={event => update({ linkType: event.target.value })}>
            <option value="">Choose a link type</option>
            {linkTypes.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
            {draft.linkType && !linkTypes.some(item => item.id === draft.linkType)
              && <option value={draft.linkType}>{draft.linkType}</option>}
          </select>
          {note("condition.link_type")}
        </Field>}
      </fieldset>
      <fieldset className={FIELDSET_CLASS}>
        <legend className={LEGEND_CLASS}>Then propose</legend>
        <Field id={fieldId("effect.action")} label="Action">
          <select {...described("effect.action")} className={SELECT_CLASS} value={draft.action}
            onChange={event => update({ action: event.target.value,
              bindings: defaultBindings(actionTypes, event.target.value, draft.type, link), cite: false })}>
            <option value="">Choose an action</option>
            {actions.map(item => <option key={item.definition.id} value={item.definition.id}>{item.definition.label}</option>)}
          </select>
          {note("effect.action")}
        </Field>
        <Field id={fieldId("effect.title")} label="Proposal title">
          <Input {...described("effect.title")} value={draft.title} maxLength={120}
            onChange={event => update({ title: event.target.value })} />
          {note("effect.title")}
        </Field>
        {parameters.map(parameter => {
          const path = `effect.parameters.${parameter.name}`;
          const choices = bindingChoices(parameter, draft.type, link);
          const binding = draft.bindings[parameter.name] ?? { mode: "", text: "" };
          const setBinding = (change: Partial<Binding>) =>
            update({ bindings: { ...draft.bindings, [parameter.name]: { ...binding, ...change } } });
          return (
            <div key={parameter.name} className="flex flex-col gap-2">
              <Field id={fieldId(path)} label={parameter.required ? `${parameter.label} (required)` : parameter.label}>
                <select {...described(path)} className={SELECT_CLASS} value={binding.mode} disabled={!choices.length}
                  onChange={event => setBinding({ mode: event.target.value as Binding["mode"] })}>
                  <option value="">{parameter.required ? "Choose a value" : "Leave empty"}</option>
                  {choices.map(choice => <option key={choice} value={choice}>{CHOICE_LABELS[choice]}</option>)}
                </select>
              </Field>
              {binding.mode === "literal" && <Field id={`${fieldId(path)}-text`} label={`${parameter.label} text`}>
                <Input id={`${fieldId(path)}-text`} value={binding.text} maxLength={200}
                  onChange={event => setBinding({ text: event.target.value })} />
              </Field>}
              {!choices.length && !messageFor(path)
                && <small className="text-xs text-muted-foreground">{bindingHint(parameter, draft.type)}</small>}
              {note(path)}
            </div>
          );
        })}
        {action && action.evidence.min_sources > 0 && <div className="flex flex-col gap-1">
          <label className={CHOICE_CLASS}>
            <input type="checkbox" className="size-4 accent-primary" {...described("effect.cite_source")} checked={draft.cite}
              onChange={event => update({ cite: event.target.checked })} />
            Cite the change&apos;s source
          </label>
          {draft.cite && <small className="text-xs text-muted-foreground">Will cite the change&apos;s source</small>}
          {note("effect.cite_source")}
        </div>}
      </fieldset>
      <div className="flex flex-col gap-1">
        <label className={CHOICE_CLASS}>
          At most
          <Input {...described("max_per_hour")} className="w-24" type="number" min={1} max={100} value={draft.perHour}
            onChange={event => update({ perHour: event.target.value })} />
          per hour
        </label>
        {note("max_per_hour")}
      </div>
      <div className="flex gap-2">
        <Button type="button" variant="outline" disabled={busy} onClick={onCancel}>Cancel</Button>
        <Button type="submit" disabled={busy}>{busy ? "Saving…" : "Save version"}</Button>
      </div>
    </form>
  );
}
