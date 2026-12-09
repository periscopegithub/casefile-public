import { useId, useState } from "react";
import type { ReactNode } from "react";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { Button } from "../ui/button";
import { Label } from "../ui/label";
import { mappingRecipeSchema } from "./datasetContracts";
import type { Dataset, DatasetTypes, DatasetUpload, MappingRecipe, MappingVersion } from "./datasetContracts";
import { compileMapping, dispositionsFor, linkDefinition, mappableProperties, sameMapping } from "./datasetMapping";
import { ValueText } from "./ValueText";

export type DatasetMappingFormProps = {
  readonly dataset: Dataset; readonly upload: DatasetUpload; readonly types: DatasetTypes;
  readonly endpoints: readonly Dataset[]; readonly mappings: readonly MappingVersion[]; readonly busy: boolean;
  readonly onSave: (recipe: MappingRecipe) => Promise<MappingVersion | null>; readonly onPreview: (version: number) => void;
  readonly pipelineFields?: readonly string[]; readonly consumedFields?: readonly string[]; readonly pipelineReady?: boolean;
  readonly initialMappingVersion?: number | undefined; readonly previewBlocked?: string;
};

const emptyRecipe: MappingRecipe = {
  source_id_field: "", display_name_field: null, properties: {}, ignored_fields: [], source: null, target: null,
};

function Field({ id, label, children }: { readonly id: string; readonly label: string; readonly children: ReactNode }) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      {children}
    </div>
  );
}

export function DatasetMappingForm({ dataset, upload, types, endpoints, mappings, busy, onSave, onPreview,
  pipelineFields = upload.fields, consumedFields = [], pipelineReady = true, initialMappingVersion, previewBlocked = "" }:
  DatasetMappingFormProps) {
  const id = useId();
  const [created, setCreated] = useState<readonly MappingVersion[]>([]);
  const versions = [...mappings, ...created.filter(item => !mappings.some(known => known.version === item.version))]
    .sort((a, b) => a.version - b.version);
  const initial = versions.find(item => item.version === initialMappingVersion);
  const initialRecipe = initial ? mappingRecipeSchema.parse(initial) : emptyRecipe;
  const [savedVersion, setSavedVersion] = useState(initial ? String(initial.version) : "");
  const saved = versions.find(item => String(item.version) === savedVersion);
  const [recipe, setRecipe] = useState<MappingRecipe>(initialRecipe);
  const [choices, setChoices] = useState(() => dispositionsFor(pipelineFields, initialRecipe, consumedFields));
  const properties = mappableProperties(dataset, types);
  const link = dataset.kind === "relationship" ? linkDefinition(dataset, types) : null;
  const compiled = compileMapping({ fields: pipelineFields, rawFields: upload.fields, consumedFields, recipe, dispositions: choices });
  const parsed = compiled.ok ? mappingRecipeSchema.safeParse(compiled.recipe) : null;
  const valid = !!parsed?.success && (dataset.kind === "object"
    ? !!recipe.display_name_field : !!recipe.source?.dataset_id && !!recipe.target?.dataset_id);
  const unchanged = !!saved && compiled.ok && sameMapping(saved, compiled.recipe);

  function changeRecipe(next: MappingRecipe) {
    setRecipe(next);
    const identities = dispositionsFor(pipelineFields, { ...next, properties: {}, ignored_fields: [] });
    setChoices(current => Object.fromEntries(pipelineFields.map(field => [field,
      current[field]?.startsWith("property:") ? current[field] : identities[field] === "identity" ? "identity"
        : current[field] === "identity" ? "" : current[field] ?? ""])));
  }
  function selectSaved(value: string) {
    setSavedVersion(value);
    const mapping = versions.find(item => String(item.version) === value);
    const next = mapping ? mappingRecipeSchema.parse(mapping) : emptyRecipe;
    setRecipe(next);
    setChoices(dispositionsFor(pipelineFields, next, consumedFields));
  }
  function save() {
    if (!parsed?.success || !valid) return;
    void onSave(parsed.data).then(version => {
      if (!version) return;
      setCreated(current => [...current, version]);
      setSavedVersion(String(version.version));
    });
  }

  const previewReady = !busy && unchanged && valid && pipelineReady && !previewBlocked;
  return (
    <section aria-label="Dataset mapping" className="flex flex-col gap-4">
      <h3 className="text-base font-semibold">3. Map fields</h3>
      <p className="text-sm text-muted-foreground">Keep identifiers as strings. Select existing
        properties{dataset.kind === "relationship" ? " of the relationship type" : ""}; retired properties are not offered. No
        schema creation or identity inference is performed. Original ignored fields remain in the download.</p>
      <Field id={`${id}-saved`} label="Saved mapping version">
        <select id={`${id}-saved`} className={SELECT_CLASS} value={savedVersion} disabled={busy}
          onChange={event => selectSaved(event.target.value)}>
          <option value="">New mapping</option>
          {versions.map(mapping => (
            <option key={mapping.version} value={mapping.version}>{`Version ${mapping.version} · ${mapping.created_by}`}</option>
          ))}
        </select>
      </Field>
      <div className="grid grid-cols-2 gap-4">
        <Field id={`${id}-source-id`} label="Stable source ID field">
          <select id={`${id}-source-id`} className={SELECT_CLASS} value={recipe.source_id_field} disabled={busy}
            onChange={event => changeRecipe({ ...recipe, source_id_field: event.target.value })}>
            <option value="">Choose source ID</option>
            {upload.fields.map(field => <option key={field} value={field}>{field}</option>)}
          </select>
        </Field>
        {dataset.kind === "object" ? (
          <Field id={`${id}-display`} label="Display name field">
            <select id={`${id}-display`} className={SELECT_CLASS} value={recipe.display_name_field ?? ""} disabled={busy}
              onChange={event => changeRecipe({ ...recipe, display_name_field: event.target.value || null })}>
              <option value="">Choose display name</option>
              {pipelineFields.map(field => <option key={field} value={field}>{field}</option>)}
            </select>
          </Field>
        ) : (
          <p className="text-sm">Link type: {link?.label ?? dataset.type_id} · {link?.directional
            ? "Directed: source → target" : "Undirected"}</p>
        )}
      </div>
      {dataset.kind === "relationship" && <>
        <div className="grid grid-cols-2 gap-4">
          {(["source", "target"] as const).map(side => (
            <fieldset key={side} className="flex flex-col gap-3 rounded-md border border-border p-3">
              <legend className="px-1 text-sm font-medium">{side === "source" ? "Source endpoint" : "Target endpoint"}</legend>
              <Field id={`${id}-${side}-field`} label={`${side} source ID column`}>
                <select id={`${id}-${side}-field`} className={SELECT_CLASS} value={recipe[side]?.field ?? ""} disabled={busy}
                  onChange={event => changeRecipe({ ...recipe,
                    [side]: { dataset_id: recipe[side]?.dataset_id ?? "", field: event.target.value } })}>
                  <option value="">Choose endpoint field</option>
                  {upload.fields.map(field => <option key={field} value={field}>{field}</option>)}
                </select>
              </Field>
              <Field id={`${id}-${side}-dataset`} label={`${side} approved dataset`}>
                <select id={`${id}-${side}-dataset`} className={SELECT_CLASS} value={recipe[side]?.dataset_id ?? ""}
                  disabled={busy} onChange={event => changeRecipe({ ...recipe,
                    [side]: { dataset_id: event.target.value, field: recipe[side]?.field ?? "" } })}>
                  <option value="">Choose approved object dataset</option>
                  {endpoints.filter(item => link?.allowed_pairs.some(pair => pair[side] === item.type_id)).map(item => (
                    <option key={item.id} value={item.id}>{`${item.name} · ${item.type_id}`}</option>
                  ))}
                </select>
              </Field>
            </fieldset>
          ))}
        </div>
        {!endpoints.length && <p className="text-sm text-muted-foreground">Approve the object datasets first. Relationship
          endpoints reference their source identifiers, never matching names.</p>}
      </>}
      <div role="region" tabIndex={0} aria-label="Source field dispositions" className="overflow-x-auto rounded-md border border-border">
        <table className="w-full text-sm">
          <thead className="bg-muted/40 text-left text-muted-foreground">
            <tr>
              <th scope="col" className="px-3 py-2 font-medium">Source field</th>
              <th scope="col" className="px-3 py-2 font-medium">Example value</th>
              <th scope="col" className="px-3 py-2 font-medium">Disposition</th>
            </tr>
          </thead>
          <tbody>
            {pipelineFields.map(field => (
              <tr key={field} className="border-t border-border align-top">
                <th scope="row" className="px-3 py-2 text-left font-mono text-xs font-normal">
                  {field}{!upload.fields.includes(field) && <span className="text-muted-foreground"> · Derived output</span>}
                </th>
                <td className="px-3 py-2">
                  {upload.fields.includes(field) ? <ValueText value={upload.sample_rows[0]?.values[field]} />
                    : <span className="text-muted-foreground">Generated at preview</span>}
                </td>
                <td className="px-3 py-2">
                  <select aria-label={`Map ${field}`} className={SELECT_CLASS} value={choices[field] ?? ""} disabled={busy}
                    onChange={event => {
                      const value = event.target.value;
                      setChoices(current => ({ ...current, [field]: value }));
                    }}>
                    <option value="">Choose disposition</option>
                    <option value="identity">Identity / name / endpoint only</option>
                    <option value="ignore">Explicitly ignore</option>
                    {consumedFields.includes(field) && <option value="consumed">Consumed by transformation</option>}
                    {properties.map(property => (
                      <option key={property.name} value={`property:${property.name}`}>
                        {`${property.label} · ${property.kind}${property.nullable ? " · nullable" : ""}`}
                      </option>
                    ))}
                  </select>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {!compiled.ok && <p role="status" className="text-sm text-muted-foreground">{compiled.error}</p>}
      <div className="flex gap-2">
        <Button type="button" variant="outline" disabled={busy || !valid || unchanged} onClick={save}>Save mapping version</Button>
        <Button type="button" disabled={!previewReady} onClick={() => {
          if (saved && previewReady) onPreview(saved.version);
        }}>Validate and preview</Button>
      </div>
      {!pipelineReady && <p role="status" className="text-sm text-muted-foreground">Select or save a valid pipeline version
        before previewing.</p>}
      {previewBlocked && <p role="status" className="text-sm text-muted-foreground">{previewBlocked}</p>}
      <p className="text-sm text-muted-foreground">{unchanged ? `Using saved version ${saved?.version}.`
        : "Save the mapping to preview it. Changing a recipe creates a new version."} Preview does not approve evidence.</p>
    </section>
  );
}
