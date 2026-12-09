import { cn } from "../lib/utils";
import {
  CARDINALITY_LABELS, facetText, interfaceSchema, linkTypeSchema, objectTypeSchema, valueTypeOf, valueTypeSchema,
} from "../typeContracts";
import type { ObjectTypeDefinition, TypeDefinition, TypeKind, TypeRegistry } from "../typeContracts";

type PropertyDefinition = ObjectTypeDefinition["properties"][number];

export function JsonDetails({ value }: { readonly value: unknown }) {
  return (
    <details className="rounded-md border border-border px-3 py-2 text-sm">
      <summary className="cursor-pointer text-muted-foreground">View JSON</summary>
      <pre className="mt-2 overflow-x-auto font-mono text-xs whitespace-pre-wrap break-all">{JSON.stringify(value, null, 2)}</pre>
    </details>
  );
}

function PropertyList({ properties, registry }: {
  readonly properties: readonly PropertyDefinition[]; readonly registry: TypeRegistry | null;
}) {
  if (!properties.length) return <p className="text-sm text-muted-foreground">No properties.</p>;
  return <ul className="flex flex-col gap-1 text-sm">{properties.map(property => {
    const valueType = valueTypeOf(registry, property.value_type);
    return <li key={property.name} className={cn(property.deprecated && "text-muted-foreground line-through")}>
      <strong className="font-medium">{property.label}</strong> <code className="font-mono text-xs">{property.name}</code> · {property.kind}{property.nullable ? " · nullable" : " · required"}
      {property.value_type && <> · {valueType?.label ?? property.value_type.id} v{property.value_type.version}
        {valueType && facetText(valueType) ? ` (${facetText(valueType)})` : ""}</>}
      {property.deprecated && " · retired"}
    </li>;
  })}</ul>;
}

export function DefinitionView({ kind, definition, registry }: {
  readonly kind: TypeKind; readonly definition: TypeDefinition; readonly registry: TypeRegistry | null;
}) {
  const typed = (() => {
    switch (kind) {
      case "object": {
        const item = objectTypeSchema.parse(definition);
        return <>
          {item.implements.length > 0 && <p>Implements {item.implements.map(ref => `${ref.id} v${ref.version}`).join(", ")}</p>}
          <PropertyList properties={item.properties} registry={registry} />
        </>;
      }
      case "link": {
        const item = linkTypeSchema.parse(definition);
        return <>
          <p>{item.directional ? "Directed" : "Undirected"} · {CARDINALITY_LABELS[item.cardinality]}</p>
          {(item.source_label || item.target_label)
            && <p>Source reads “{item.source_label || item.label}” · target reads “{item.target_label || item.label}”</p>}
          <ul className="flex flex-col gap-1">{item.allowed_pairs.map(pair => <li key={`${pair.source}:${pair.target}`}>
            {pair.source} {item.directional ? "→" : "↔"} {pair.target}</li>)}</ul>
          <PropertyList properties={item.properties} registry={registry} />
        </>;
      }
      case "value": {
        const item = valueTypeSchema.parse(definition);
        return <p>Holds {item.base} values{facetText(item) ? `: ${facetText(item)}` : ""}{item.unit ? ` · unit ${item.unit}` : ""}</p>;
      }
      case "interface": {
        const item = interfaceSchema.parse(definition);
        return <PropertyList properties={item.properties} registry={registry} />;
      }
    }
  })();
  return (
    <div className="flex flex-col gap-3 text-sm">
      {definition.description && <p>{definition.description}</p>}
      {typed}
      <JsonDetails value={definition} />
    </div>
  );
}
