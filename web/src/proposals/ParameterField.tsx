import { useId } from "react";
import type { Presentation } from "../api/contracts";
import { Input } from "../ui/input";
import { Label } from "../ui/label";
import { EntityPicker } from "./EntityPicker";
import type { ActionParameter, ActionType, TypeRegistry } from "./proposalContracts";
import type { DraftLink, DraftObject } from "./proposalDraft";
import { linkEndpoints, linkTypeOptions, objectTypeOptions } from "./proposalTypes";

export const SELECT_CLASS = "h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm text-foreground";

export function ParameterField({
  parameter, definition, values, known, links, tasks, registry, presentation, onChange,
}: {
  readonly parameter: ActionParameter;
  readonly definition: ActionType;
  readonly values: Readonly<Record<string, string>>;
  readonly known: ReadonlyMap<string, DraftObject>;
  readonly links: readonly DraftLink[];
  readonly tasks: readonly { readonly id: string; readonly title: string }[];
  readonly registry: TypeRegistry | null;
  readonly presentation: Presentation | null;
  readonly onChange: (value: string, picked?: DraftObject) => void;
}) {
  const id = useId();
  const value = values[parameter.name] ?? "";
  const label = parameter.label;

  if (parameter.kind === "text") {
    return (
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={id}>{label}</Label>
        <Input id={id} value={value} maxLength={parameter.max_length} onChange={event => onChange(event.target.value)} />
      </div>
    );
  }

  if (parameter.kind === "object") {
    const picked = value ? known.get(value) ?? { id: value } : null;
    return (
      <div className="flex flex-col gap-1.5">
        <span className="text-sm leading-none font-medium">{label}</span>
        <EntityPicker label={label} objectTypes={parameter.object_types} value={picked} presentation={presentation}
          onPick={next => { if (next) onChange(next.id, next); else onChange(""); }} />
      </div>
    );
  }

  let options: readonly { readonly id: string; readonly label: string }[] = [];
  let blocked: readonly [string, string] | null = null;
  switch (parameter.kind) {
    case "link":
      options = links.map(link => ({ id: link.id, label: link.label ?? `Link ${link.id}` }));
      break;
    case "task":
      options = tasks.map(task => ({ id: task.id, label: task.title }));
      break;
    case "object_type":
      options = objectTypeOptions(registry, presentation, parameter);
      break;
    case "link_type": {
      const endpoints = linkEndpoints(definition, parameter.name, values, objectId => known.get(objectId)?.type_id);
      options = linkTypeOptions(registry, presentation, parameter, endpoints);
      if (registry && endpoints && !options.length) blocked = endpoints;
      break;
    }
  }

  if (parameter.kind === "link" && !options.length) {
    return (
      <div className="flex flex-col gap-1.5">
        <span className="text-sm leading-none font-medium">{label}</span>
        <p className="text-sm text-muted-foreground">Open an entity or the graph to choose a link.</p>
      </div>
    );
  }

  const typeLabel = (typeId: string) => presentation?.object_types[typeId]?.label
    ?? registry?.object_types.find(item => item.id === typeId)?.label ?? typeId;
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      <select id={id} className={SELECT_CLASS} value={options.some(option => option.id === value) ? value : ""}
        onChange={event => onChange(event.target.value)}>
        <option value="">{`Choose ${label.toLowerCase()}`}</option>
        {options.map(option => <option key={option.id} value={option.id}>{option.label}</option>)}
      </select>
      {blocked && (
        <p className="text-sm text-destructive">
          {`No relationship allows ${typeLabel(blocked[0])} → ${typeLabel(blocked[1])}. Swap the two entities or choose others.`}
        </p>
      )}
    </div>
  );
}
