import { useEffect, useMemo, useState } from "react";
import { z } from "zod";
import { SELECT_CLASS } from "../proposals/ParameterField";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { createPipelineSchema, pipelineOpSchema, pipelineSchema, pipelineStepsSchema, pipelineVersionSchema } from "./pipelineContracts";
import type { Pipeline, PipelineRef, PipelineVersion } from "./pipelineContracts";
import { emptyPipelineState, inspectPipeline, movePipelineStep, newPipelineStep, pinnedPipelineVersion,
  pipelineEditorReducer } from "./pipelineState";
import type { PipelineEditorAction } from "./pipelineState";
import { PipelineStepEditor } from "./PipelineStepEditor";
import { Field } from "./PipelineValueEditor";
import { useDataRequest } from "./useDataRequest";
import { useJoinReferences } from "./useJoinReferences";
import { useLoad } from "./useLoad";

export type PipelineSelection = {
  readonly pipelineId: string; readonly version: PipelineVersion | null; readonly ready: boolean;
};
type PipelineEditorProps = {
  readonly fields: readonly string[]; readonly busy: boolean;
  readonly datasetId: string; readonly datasetKind: "object" | "relationship";
  readonly initialPipeline?: PipelineRef | null | undefined;
  readonly initialPipelineId?: string | undefined;
  readonly onSelection: (selection: PipelineSelection) => void;
};

const PIPELINES = z.array(pipelineSchema);
const VERSIONS = z.array(pipelineVersionSchema);
const LOAD_FAILED = "Unable to load pipeline recipes. Check your connection and try again.";

export function PipelineEditor(props: PipelineEditorProps) {
  return <PipelineEditorScope key={JSON.stringify([props.datasetId, props.datasetKind])} {...props} />;
}

function PipelineEditorScope({ fields, busy, datasetKind, onSelection, initialPipeline, initialPipelineId }: PipelineEditorProps) {
  const [state, setState] = useState({ ...emptyPipelineState,
    pipelineId: initialPipeline?.pipeline_id ?? initialPipelineId ?? "" });
  const [prefillPending, setPrefillPending] = useState(!!initialPipeline);
  const [created, setCreated] = useState<readonly Pipeline[]>([]);
  const [saved, setSaved] = useState<readonly PipelineVersion[]>([]);
  const [name, setName] = useState("");
  const [formEpoch, setFormEpoch] = useState(0);
  const { run, busy: saving, error } = useDataRequest();
  const listed = useLoad("pipelines", PIPELINES, LOAD_FAILED);
  const pipelines = useMemo(() => {
    const loaded = listed.value ?? [];
    return [...loaded, ...created.filter(item => !loaded.some(entry => entry.id === item.id))];
  }, [listed.value, created]);
  const known = state.pipelineId !== "" && state.pipelineId !== "new" && pipelines.some(item => item.id === state.pipelineId);
  const loadedVersions = useLoad(known ? `pipelines/${encodeURIComponent(state.pipelineId)}/versions` : null, VERSIONS, LOAD_FAILED);
  const versions = useMemo(() => {
    const loaded = loadedVersions.value ?? [];
    const extra = saved.filter(item => item.pipeline_id === state.pipelineId
      && !loaded.some(entry => entry.version === item.version));
    return [...extra, ...loaded].sort((left, right) => right.version - left.version);
  }, [loadedVersions.value, saved, state.pipelineId]);
  const analysis = inspectPipeline(fields, state.steps, datasetKind);
  const join = state.steps.find(step => step.op === "join");
  const references = useJoinReferences(!!join && datasetKind === "object", join?.reference ?? null);
  const selectedReference = references.references.find(item => item.manifest.dataset_id === join?.reference.dataset_id
    && item.manifest.revision_id === join.reference.revision_id);
  const joinReady = !join || (datasetKind === "object" && !references.loading && !references.error && !!selectedReference
    && Object.keys(join.outputs).every(field => selectedReference.fields.includes(field)));
  const locked = busy || saving;
  const loading = listed.status === "loading" || loadedVersions.status === "loading";
  const loadError = listed.error || loadedVersions.error;

  useEffect(() => {
    onSelection({ pipelineId: state.pipelineId, version: state.version,
      ready: !state.pipelineId || (!!state.version && joinReady && !analysis.problems.length) });
  }, [state.pipelineId, state.version, joinReady, analysis.problems.length, onSelection]);
  useEffect(() => {
    if (listed.status !== "ready" || prefillPending || state.pipelineId === "" || state.pipelineId === "new") return;
    if (!pipelines.some(item => item.id === state.pipelineId)) setState(emptyPipelineState);
  }, [listed.status, prefillPending, pipelines, state.pipelineId]);
  useEffect(() => {
    if (!prefillPending || !initialPipeline || !versions.length) return;
    const pinned = pinnedPipelineVersion(versions, initialPipeline);
    if (pinned) { setState(current => pipelineEditorReducer(current, { type: "version", version: pinned })); setPrefillPending(false); }
  }, [versions, prefillPending, initialPipeline]);

  function update(action: PipelineEditorAction) {
    setPrefillPending(false);
    if (action.type !== "edit") setFormEpoch(value => value + 1);
    const next = pipelineEditorReducer(state, action);
    setState(next);
    onSelection({ pipelineId: next.pipelineId, version: next.version,
      ready: !next.pipelineId || (!!next.version && !next.steps.some(step => step.op === "join")) });
  }
  function reorder(steps: Parameters<typeof movePipelineStep>[0]) {
    setFormEpoch(value => value + 1);
    update({ type: "edit", steps });
  }
  const parsed = pipelineStepsSchema.safeParse(state.steps);
  const canSave = !!state.pipelineId && !state.version && !prefillPending && !analysis.problems.length && parsed.success && joinReady;
  const joinBlocked = !!join || datasetKind !== "object";

  return (
    <section aria-label="Transformation pipeline" className="flex flex-col gap-4 rounded-lg border border-border bg-card p-4">
      <h3 className="text-base font-semibold">Transformation pipeline</h3>
      <p className="text-sm text-muted-foreground">
        Apply up to 20 steps in order, with at most one join to an approved reference. Raw identifiers stay intact. Saving
        a pipeline version publishes nothing.
      </p>
      <Field label="Named pipeline">{id => (
        <select id={id} className={SELECT_CLASS} value={state.pipelineId} disabled={locked}
          onChange={event => { setName(""); update({ type: "pipeline", id: event.target.value }); }}>
          <option value="">No pipeline · use original rows</option>
          <option value="new">Create a named pipeline</option>
          {state.pipelineId && state.pipelineId !== "new" && !known
            && <option value={state.pipelineId} disabled>{state.pipelineId}</option>}
          {pipelines.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
      )}</Field>
      {loading && <p role="status" className="text-sm text-muted-foreground">Loading pipeline recipes…</p>}
      {prefillPending && !loading && <p role="alert" className="text-sm text-destructive">
        The pinned pipeline version is unavailable. Refresh recipes before preparing this rerun.
      </p>}
      {(loadError || error) && <div role="alert" className="flex flex-col gap-2 text-sm text-destructive">
        <p>{loadError || error}</p>
        <p>Retry an uncertain save with the same inputs to reuse its request ID.</p>
        <div>
          <Button type="button" variant="outline" size="sm" disabled={locked}
            onClick={() => { listed.reload(); loadedVersions.reload(); }}>Refresh pipelines</Button>
        </div>
      </div>}
      {state.pipelineId && <form className="flex flex-col gap-4" onSubmit={event => {
        event.preventDefault();
        if (!canSave || locked || !parsed.success) return;
        void run(async client => {
          let id = state.pipelineId;
          if (id === "new") {
            const payload = createPipelineSchema.omit({ request_id: true }).parse({ name });
            const made = await client.post("pipelines", payload, pipelineSchema);
            if (!made) return;
            id = made.id;
            setCreated(current => [...current.filter(item => item.id !== made.id), made]);
          }
          const version = await client.post(`pipelines/${encodeURIComponent(id)}/versions`, { steps: parsed.data }, pipelineVersionSchema);
          if (version) {
            setSaved(current => [version, ...current.filter(item => item.pipeline_id !== version.pipeline_id
              || item.version !== version.version)]);
            update({ type: "version", version });
          }
        });
      }}>
        <fieldset disabled={locked} className="flex flex-col gap-4">
          <legend className="sr-only">Ordered recipe</legend>
          {state.pipelineId === "new"
            ? <Field label="Pipeline name">{id => (
              <Input id={id} value={name} required maxLength={120} onChange={event => setName(event.target.value)} />
            )}</Field>
            : <Field label="Immutable pipeline version">{id => (
              <select id={id} className={SELECT_CLASS} value={state.version?.version ?? ""}
                onChange={event => update({ type: "version",
                  version: versions.find(item => String(item.version) === event.target.value) ?? null })}>
                <option value="">New version draft</option>
                {versions.map(item => <option key={item.version} value={item.version}>
                  Version {item.version} · engine {item.engine_version} · {item.created_by}
                </option>)}
              </select>
            )}</Field>}
          <p role="status" className="text-sm">
            {state.version ? `Selected immutable version ${state.version.version}. Editing creates a new draft.`
              : "Unsaved recipe. Save a version before validating rows."}
          </p>
          {join && <div className="flex flex-col gap-2">
            {datasetKind !== "object" && <p role="alert" className="text-sm text-destructive">Join recipes require an object target dataset.</p>}
            {references.loading && <p role="status" className="text-sm text-muted-foreground">Loading approved references…</p>}
            {references.error && <p role="alert" className="text-sm text-destructive">{references.error}</p>}
            <div>
              <Button type="button" variant="outline" size="sm" disabled={references.loading}
                onClick={references.refresh}>Refresh approved references</Button>
            </div>
            {!references.loading && !joinReady && <p role="alert" className="text-sm text-destructive">
              Choose an available approved reference and valid output fields before saving or previewing this recipe.
            </p>}
          </div>}
          <ol className="flex flex-col gap-3">
            {state.steps.map((step, index) => <li key={`${index}-${step.op}`}>
              <fieldset className="flex flex-col gap-3 rounded-md border border-border p-3">
                <legend className="px-1 text-sm font-medium">Step {index + 1} · {step.op}</legend>
                <PipelineStepEditor key={`${formEpoch}-${index}`} step={step} fields={analysis.fieldsBefore[index] ?? []}
                  rawFields={fields} references={references.references}
                  onChange={next => update({ type: "edit", steps: state.steps.map((item, position) => index === position ? next : item) })} />
                <div className="flex gap-2">
                  <Button type="button" variant="outline" size="sm" disabled={index === 0} aria-label={`Move step ${index + 1} up`}
                    onClick={() => reorder(movePipelineStep(state.steps, index, -1))}>Move up</Button>
                  <Button type="button" variant="outline" size="sm" disabled={index === state.steps.length - 1}
                    aria-label={`Move step ${index + 1} down`}
                    onClick={() => reorder(movePipelineStep(state.steps, index, 1))}>Move down</Button>
                  <Button type="button" variant="outline" size="sm" aria-label={`Remove step ${index + 1}`}
                    onClick={() => reorder(state.steps.filter((_, position) => position !== index))}>Remove step</Button>
                </div>
              </fieldset>
            </li>)}
          </ol>
          <Field label="Add transformation">{id => (
            <select id={id} className={SELECT_CLASS} value="" disabled={state.steps.length >= 20} onChange={event => {
              const op = pipelineOpSchema.parse(event.target.value);
              if (op === "join" && joinBlocked) return;
              update({ type: "edit", steps: [...state.steps, newPipelineStep(op, analysis.fields[0] ?? "")] });
            }}>
              <option value="">Choose a step…</option>
              {pipelineOpSchema.options.map(op => <option key={op} value={op} disabled={op === "join" && joinBlocked}>{op}</option>)}
            </select>
          )}</Field>
          <p className="text-sm text-muted-foreground">{state.steps.length} / 20 steps</p>
          {!!analysis.problems.length && <ul role="alert" className="list-disc pl-5 text-sm text-destructive">
            {analysis.problems.map((problem, index) => <li key={index}>{problem}</li>)}
          </ul>}
          {!parsed.success && <ul role="alert" className="list-disc pl-5 text-sm text-destructive">
            {parsed.error.issues.map((issue, index) => <li key={index}>
              Step {typeof issue.path[0] === "number" ? issue.path[0] + 1 : "recipe"}: {issue.message}
            </li>)}
          </ul>}
          <div>
            <Button type="submit" variant="outline" disabled={!canSave || (state.pipelineId === "new" && !name.trim())}>
              {saving ? "Saving…" : "Save pipeline version"}
            </Button>
          </div>
        </fieldset>
      </form>}
    </section>
  );
}
