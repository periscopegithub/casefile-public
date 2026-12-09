import type { Dataset, DatasetProperty, DatasetTypes, MappingRecipe } from "./datasetContracts";

type TypeChoice = { readonly id: string; readonly label: string; readonly version: number };

export function typeChoices(types: DatasetTypes, kind: "object" | "relationship"): TypeChoice[] {
  const entries = kind === "object" ? types.object_types : types.link_types;
  return entries.filter(entry => entry.status !== "deprecated")
    .map(entry => ({ id: entry.id, label: entry.label, version: entry.definition.version }));
}

export function mappableProperties(dataset: Pick<Dataset, "kind" | "type_id" | "type_version">, types: DatasetTypes): DatasetProperty[] {
  const entries = dataset.kind === "object" ? types.object_types : types.link_types;
  const entry = entries.find(item => item.id === dataset.type_id && item.definition.version === dataset.type_version);
  return (entry?.definition.properties ?? []).filter(property => !property.deprecated);
}

export function linkDefinition(dataset: Pick<Dataset, "type_id" | "type_version">,
  types: DatasetTypes): DatasetTypes["link_types"][number]["definition"] | null {
  return types.link_types.find(item => item.id === dataset.type_id && item.definition.version === dataset.type_version)
    ?.definition ?? null;
}

export function uploadContentType(name: string): "text/csv" | "application/json" {
  return /\.csv$/i.test(name) ? "text/csv" : "application/json";
}

export type MappingChoices = Readonly<Record<string, string>>;
export function sameMapping(left: MappingRecipe, right: MappingRecipe): boolean {
  return left.source_id_field === right.source_id_field && left.display_name_field === right.display_name_field
    && left.source?.field === right.source?.field && left.source?.dataset_id === right.source?.dataset_id
    && left.target?.field === right.target?.field && left.target?.dataset_id === right.target?.dataset_id
    && JSON.stringify(Object.entries(left.properties).sort()) === JSON.stringify(Object.entries(right.properties).sort())
    && JSON.stringify([...left.ignored_fields].sort()) === JSON.stringify([...right.ignored_fields].sort());
}
export function uploadProblem(file: Pick<File, "name" | "size">): string {
  if (file.size > 2 * 1024 * 1024) return "Choose a file no larger than 2 MiB.";
  if (!file.size) return "The selected file is empty.";
  if (/[\\/:]/.test(file.name) || !/\.(csv|json)$/i.test(file.name)) return "Choose a local .csv or .json file, not a path, archive or URL.";
  return "";
}

function identityFields(recipe: MappingRecipe): Set<string> {
  return new Set([recipe.source_id_field, recipe.display_name_field, recipe.source?.field, recipe.target?.field].filter(field => typeof field === "string"));
}

export function dispositionsFor(fields: readonly string[], recipe: MappingRecipe, consumedFields: readonly string[] = []): MappingChoices {
  const identities = identityFields(recipe);
  return Object.fromEntries(fields.map(field => [field, recipe.properties[field]
    ? `property:${recipe.properties[field]}` : recipe.ignored_fields.includes(field)
      ? "ignore" : identities.has(field) ? "identity" : consumedFields.includes(field) ? "consumed" : ""]));
}

type CompileResult = { readonly ok: true; readonly recipe: MappingRecipe } | { readonly ok: false; readonly error: string };
export function compileMapping({ fields, recipe, dispositions, rawFields = fields, consumedFields = [] }: {
  readonly fields: readonly string[]; readonly recipe: MappingRecipe; readonly dispositions: MappingChoices;
  readonly rawFields?: readonly string[]; readonly consumedFields?: readonly string[];
}): CompileResult {
  const identities = identityFields(recipe);
  if (!recipe.source_id_field || [...identities].some(field => !fields.includes(field))) return { ok: false, error: "Select identity fields present in this upload." };
  if ([recipe.source_id_field, recipe.source?.field, recipe.target?.field].some(field => field !== undefined && !rawFields.includes(field))) return { ok: false, error: "Source IDs and relationship endpoints must use original raw fields." };
  const properties: Record<string, string> = {};
  const ignored: string[] = [];
  for (const field of fields) {
    const choice = dispositions[field] ?? "";
    if (choice.startsWith("property:")) {
      const target = choice.slice(9);
      if (!target || Object.values(properties).includes(target)) return { ok: false, error: "Each property may be mapped from only one source field." };
      properties[field] = target;
    } else if (choice === "consumed" && consumedFields.includes(field) && !identities.has(field)) continue;
    else if (choice === "ignore" && !identities.has(field)) ignored.push(field);
    else if (choice !== "identity" || !identities.has(field)) return { ok: false, error: `Choose a property or explicit ignore for ${field}. Identity fields cannot be ignored.` };
  }
  return { ok: true, recipe: { ...recipe, properties, ignored_fields: ignored } };
}
