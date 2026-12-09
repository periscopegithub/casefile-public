import { useId, useState } from "react";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { Label } from "../ui/label";
import { MutationStatus } from "./MutationStatus";
import { summaryDefinitionSchema, summaryVersionSchema } from "./summaryContracts";
import type { SummaryMeasure, SummaryVersion } from "./summaryContracts";
import { useInsightsMutation } from "./useInsightsMutation";

const FIELD = "flex flex-col gap-1.5";
const FIELDSET = "flex flex-col gap-3 rounded-md border border-border p-3";

export function SummaryDefinitionEditor({ path, datasetId, properties, version, onSaved, loading = false }: {
  readonly path: string; readonly datasetId: string; readonly properties: readonly string[];
  readonly version: SummaryVersion | null; readonly onSaved: (version: SummaryVersion) => void;
  readonly loading?: boolean;
}) {
  const id = useId();
  const [groups, setGroups] = useState<readonly string[]>(version?.group_by ?? []);
  const [measures, setMeasures] = useState<readonly SummaryMeasure[]>(version?.measures ?? [{ op: "count", name: "Rows" }]);
  const mutation = useInsightsMutation(summaryVersionSchema, onSaved);
  const locked = loading || mutation.locked;
  const parsed = summaryDefinitionSchema.safeParse({ dataset_id: datasetId, group_by: groups, measures });
  const fields = [...new Set([...properties, ...groups, ...measures.flatMap(item => item.op === "sum"
    ? [item.property, ...(item.currency_property ? [item.currency_property] : [])] : [])])].sort();
  const update = (index: number, measure: SummaryMeasure) =>
    setMeasures(current => current.map((item, position) => position === index ? measure : item));
  const options = fields.map(field => <option key={field} value={field}>{field}</option>);
  return (
    <details open={!version} className="rounded-md border border-border p-4 text-sm">
      <summary className="cursor-pointer font-medium">
        {version ? `Edit definition v${version.version} as a new immutable version` : "Create definition version"}
      </summary>
      <div className="mt-3 flex flex-col gap-3">
        <p className="text-muted-foreground">Count all input rows, or sum mapped numeric properties. Decimal sums keep exact
          source precision. Monetary sums require a currency grouping.</p>
        <form className="flex flex-col gap-3" onSubmit={event => {
          event.preventDefault();
          if (parsed.success && !locked) mutation.submit({ path: `${path}/versions`, payload: parsed.data });
        }}>
          <fieldset disabled={locked} className={FIELDSET}>
            <legend className="px-1 font-medium">Grouping (0–3 properties)</legend>
            {groups.map((group, index) => (
              <div key={index} className="flex items-end gap-2">
                <div className={`${FIELD} flex-1`}>
                  <Label htmlFor={`${id}-group-${index}`}>Grouping {index + 1}</Label>
                  <select id={`${id}-group-${index}`} className={SELECT_CLASS} value={group}
                    onChange={event => setGroups(current => current.map((item, position) => position === index
                      ? event.target.value : item))}>
                    <option value="">Select property</option>{options}
                  </select>
                </div>
                <Button type="button" variant="outline"
                  onClick={() => setGroups(current => current.filter((_, position) => position !== index))}>
                  {`Remove grouping ${index + 1}`}
                </Button>
              </div>
            ))}
            <div>
              <Button type="button" variant="outline" disabled={groups.length >= 3}
                onClick={() => setGroups(current => [...current, ""])}>Add grouping</Button>
            </div>
          </fieldset>
          <fieldset disabled={locked} className={FIELDSET}>
            <legend className="px-1 font-medium">Measures (1–10)</legend>
            {measures.map((measure, index) => {
              const base = `${id}-measure-${index}`;
              return (
                <div key={index} className="flex flex-col gap-3 rounded-md border border-border p-3">
                  <div className="grid grid-cols-2 gap-3">
                    <div className={FIELD}>
                      <Label htmlFor={`${base}-name`}>Measure {index + 1} name</Label>
                      <Input id={`${base}-name`} value={measure.name} maxLength={200} required
                        onChange={event => update(index, { ...measure, name: event.target.value })} />
                    </div>
                    <div className={FIELD}>
                      <Label htmlFor={`${base}-op`}>Measure {index + 1} operation</Label>
                      <select id={`${base}-op`} className={SELECT_CLASS} value={measure.op}
                        onChange={event => update(index, event.target.value === "sum"
                          ? { op: "sum", name: measure.name, property: "", currency_property: null }
                          : { op: "count", name: measure.name })}>
                        <option value="count">Count rows</option>
                        <option value="sum">Sum property</option>
                      </select>
                    </div>
                    {measure.op === "sum" && <>
                      <div className={FIELD}>
                        <Label htmlFor={`${base}-property`}>Measure {index + 1} property</Label>
                        <select id={`${base}-property`} className={SELECT_CLASS} value={measure.property} required
                          onChange={event => update(index, { ...measure, property: event.target.value })}>
                          <option value="">Select numeric property</option>{options}
                        </select>
                      </div>
                      <div className={FIELD}>
                        <Label htmlFor={`${base}-currency`}>Measure {index + 1} currency property</Label>
                        <select id={`${base}-currency`} className={SELECT_CLASS} value={measure.currency_property ?? ""}
                          onChange={event => update(index, { ...measure, currency_property: event.target.value || null })}>
                          <option value="">Automatic for monetary properties</option>{options}
                        </select>
                      </div>
                    </>}
                  </div>
                  <div>
                    <Button type="button" variant="outline" disabled={measures.length === 1}
                      onClick={() => setMeasures(current => current.filter((_, position) => position !== index))}>
                      {`Remove measure ${index + 1}`}
                    </Button>
                  </div>
                </div>
              );
            })}
            <div>
              <Button type="button" variant="outline" disabled={measures.length >= 10}
                onClick={() => setMeasures(current => [...current, { op: "count", name: `Measure ${current.length + 1}` }])}>
                Add measure
              </Button>
            </div>
          </fieldset>
          {!parsed.success && <p role="status" className="text-muted-foreground">{parsed.error.issues.map(issue => issue.message)
            .join(" ")}</p>}
          <div><Button type="submit" disabled={locked || !parsed.success}>Save new definition version</Button></div>
        </form>
        <MutationStatus {...mutation} />
      </div>
    </details>
  );
}
