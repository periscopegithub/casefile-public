import { useEffect, useId, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { errorMessage } from "../api/client";
import type { Presentation } from "../api/contracts";
import { useApi } from "../api/session";
import { usePresentation } from "../api/usePresentation";
import { entityCardSchema } from "../entities/entityContracts";
import { isAbort } from "../entities/entityRequests";
import { Button } from "../ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "../ui/dialog";
import { Input } from "../ui/input";
import { Label } from "../ui/label";
import { Textarea } from "../ui/textarea";
import { ParameterField, SELECT_CLASS } from "./ParameterField";
import type { ActionParameter, ActionTypeEntry, ProposalReceipt, TypeRegistry } from "./proposalContracts";
import type { DraftObject, PinCandidate, ProposalDraft } from "./proposalDraft";
import {
  localToday, pinPayload, proofReady, proofStatus, proposalPayload, sourceDateError,
} from "./proposalPayload";
import type { ProofState, ProposalPayload } from "./proposalPayload";
import { ProposalSources, useDraftProof } from "./ProposalSources";
import { announceProposal, submitProposal } from "./proposalToast";
import {
  changesGraph, linkEndpoints, linkTypeOptions, needsProof, objectTypeOptions, prefill, proposableTypes, swap, swappable,
} from "./proposalTypes";
import { httpStatus, useActionTypes, useTypeRegistry, useWorkspaceVersion } from "./useProposalData";

export { prefill, proposableTypes } from "./proposalTypes";

const DRAFT_MISSING = "One of the drafted entities could not be found.";

type Sender = {
  readonly busy: boolean;
  readonly error: string;
  readonly send: (payload: ProposalPayload) => void;
};

const titleValid = (title: string) => title.trim().length >= 3 && title.trim().length <= 200;

function Alert({ children }: { readonly children: ReactNode }) {
  return <p role="alert" className="text-sm text-destructive">{children}</p>;
}

function Footer({ ready, busy, onCancel, onSubmit }: {
  readonly ready: boolean;
  readonly busy: boolean;
  readonly onCancel: () => void;
  readonly onSubmit: () => void;
}) {
  return (
    <DialogFooter>
      <Button type="button" variant="ghost" disabled={busy} onClick={onCancel}>Cancel</Button>
      <Button type="button" disabled={!ready || busy} onClick={onSubmit}>
        {busy ? "Submitting…" : "Submit for approval"}
      </Button>
    </DialogFooter>
  );
}

function PinForm({ pin, draft, version, sender, onCancel }: {
  readonly pin: PinCandidate;
  readonly draft: ProposalDraft;
  readonly version: number | null;
  readonly sender: Sender;
  readonly onCancel: () => void;
}) {
  const titleId = useId();
  const reasonId = useId();
  const [title, setTitle] = useState(draft.title ?? "");
  const [reason, setReason] = useState("");
  const [key] = useState(() => crypto.randomUUID());
  const reasonValid = reason.trim().length >= 3 && reason.trim().length <= 2000;
  const ready = version !== null && titleValid(title) && reasonValid;
  const rows = [["Property", pin.property_label], ["Value", pin.text], ["Source", pin.source],
    ["Source date", pin.source_date]].filter(([, value]) => value);
  return (
    <form className="flex flex-col gap-4" onSubmit={event => event.preventDefault()}>
      <dl aria-label="Proposed value" className="grid grid-cols-[120px_1fr] gap-x-4 gap-y-1.5 text-sm">
        {rows.map(([term, value]) => (
          <div key={term} className="contents">
            <dt className="text-muted-foreground">{term}</dt>
            <dd className="text-foreground">{value}</dd>
          </div>
        ))}
      </dl>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={titleId}>Title</Label>
        <Input id={titleId} value={title} maxLength={200} disabled={sender.busy}
          onChange={event => setTitle(event.target.value)} />
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={reasonId}>Reason</Label>
        <Textarea id={reasonId} value={reason} maxLength={2000} required disabled={sender.busy}
          onChange={event => setReason(event.target.value)} />
      </div>
      {sender.error && <Alert>{sender.error}</Alert>}
      <Footer ready={ready} busy={sender.busy} onCancel={onCancel}
        onSubmit={() => { if (ready && version !== null) sender.send(pinPayload(pin, title, reason, version, key)); }} />
    </form>
  );
}

type Resolved = { readonly objects: readonly DraftObject[] | null; readonly missing: boolean };

function useResolvedObjects(objects: readonly DraftObject[]): Resolved {
  const api = useApi();
  const json = JSON.stringify(objects);
  const [state, setState] = useState<{ readonly json: string; readonly resolved: Resolved } | null>(null);
  useEffect(() => {
    const drafted = JSON.parse(json) as DraftObject[];
    const controller = new AbortController();
    const resolve = async (object: DraftObject): Promise<DraftObject | null> => {
      if (object.name && object.type_id) return object;
      try {
        const raw = await api.get(`objects/${encodeURIComponent(object.id)}`, { signal: controller.signal }).json();
        const card = entityCardSchema.parse(raw);
        return { id: card.object.id, name: card.object.name, type_id: card.object.type_id };
      } catch (cause: unknown) {
        if (httpStatus(cause) === 404) return null;
        throw cause;
      }
    };
    Promise.all(drafted.map(resolve))
      .then(found => {
        if (controller.signal.aborted) return;
        const kept = found.filter((object): object is DraftObject => object !== null);
        setState({ json, resolved: { objects: kept, missing: kept.length < found.length } });
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted || isAbort(cause)) return;
        setState({ json, resolved: { objects: [], missing: true } });
      });
    return () => controller.abort();
  }, [api, json]);
  return state?.json === json ? state.resolved : { objects: null, missing: false };
}

function offered(parameter: ActionParameter, value: string, registry: TypeRegistry | null,
  presentation: Presentation | null, endpoints: readonly [string, string] | null): boolean {
  if (parameter.kind === "object_type") {
    return objectTypeOptions(registry, presentation, parameter).some(option => option.id === value);
  }
  if (parameter.kind === "link_type") {
    return linkTypeOptions(registry, presentation, parameter, endpoints).some(option => option.id === value);
  }
  return true;
}

function ActionForm({ draft, version, tasks, sender, onCancel }: {
  readonly draft: ProposalDraft;
  readonly version: number | null;
  readonly tasks: readonly { readonly id: string; readonly title: string }[];
  readonly sender: Sender;
  readonly onCancel: () => void;
}) {
  const actionId = useId();
  const titleId = useId();
  const dateId = useId();
  const { presentation } = usePresentation();
  const actionTypes = useActionTypes();
  const resolved = useResolvedObjects(draft.objects ?? []);
  const [picked, setPicked] = useState<ReadonlyMap<string, DraftObject>>(new Map());
  const known = useMemo(() => {
    const map = new Map<string, DraftObject>();
    for (const object of resolved.objects ?? []) map.set(object.id, object);
    for (const [id, object] of picked) map.set(id, object);
    return map;
  }, [resolved.objects, picked]);
  const choices: readonly ActionTypeEntry[] = resolved.objects === null ? []
    : proposableTypes(actionTypes.entries, { entry: draft.entry, objects: resolved.objects });
  const [chosen, setChosen] = useState<string | null>(null);
  const entry = choices.find(item => item.definition.id === (chosen ?? draft.action)) ?? choices[0];
  const definition = entry?.definition;
  const typed = definition?.parameters.some(item => item.kind === "object_type" || item.kind === "link_type") ?? false;
  const types = useTypeRegistry(typed);
  const [title, setTitle] = useState(draft.title ?? "");
  const [today] = useState(() => localToday());
  const [sourceDate, setSourceDate] = useState(today);
  const drafted = useDraftProof(draft.proof);
  const [editedProof, setProof] = useState<ProofState | null>(null);
  const proof = editedProof ?? drafted;
  const [key] = useState(() => crypto.randomUUID());
  const typeOf = (id: string) => known.get(id)?.type_id;

  const [params, setParams] = useState<{ readonly id: string; readonly values: Readonly<Record<string, string>> }>(
    { id: "", values: {} });
  const prefilled = definition && params.id !== definition.id
    ? { id: definition.id, values: prefill(definition, { ...draft, objects: resolved.objects ?? [] }, typeOf) }
    : params;
  if (prefilled !== params) setParams(prefilled);
  const values = prefilled.values;

  const graph = definition ? changesGraph(definition) : false;
  const required = definition ? needsProof(definition) : false;
  const dateError = graph ? sourceDateError(sourceDate, today) : "";
  const parametersReady = definition?.parameters.every(parameter => {
    const value = values[parameter.name] ?? "";
    if (!value) return !parameter.required;
    const endpoints = parameter.kind === "link_type" ? linkEndpoints(definition, parameter.name, values, typeOf) : null;
    return offered(parameter, value, types.registry, presentation, endpoints);
  }) ?? false;
  const ready = Boolean(entry) && version !== null && titleValid(title) && parametersReady && !dateError
    && proofReady(proofStatus(proof), required);
  const swapLabel = definition ? swappable(definition) : "";
  const loading = actionTypes.loading || resolved.objects === null;

  const edit = (name: string, value: string, object?: DraftObject) => {
    if (object) setPicked(current => new Map(current).set(object.id, object));
    setParams(current => ({ id: current.id, values: { ...current.values, [name]: value } }));
  };
  const submit = () => {
    if (!ready || !entry || version === null) return;
    sender.send(proposalPayload({ title, entry, parameters: values, sourceDate, proof, origin: draft.origin ?? null,
      expectedVersion: version, idempotencyKey: key }));
  };

  return (
    <form className="flex flex-col gap-4" onSubmit={event => event.preventDefault()}>
      {resolved.missing && <Alert>{DRAFT_MISSING}</Alert>}
      {actionTypes.error && <Alert>{actionTypes.error}</Alert>}
      {types.error && <Alert>{types.error}</Alert>}
      {!loading && !choices.length && !actionTypes.error && (
        <p className="text-sm text-muted-foreground">No action type applies here.</p>
      )}
      {choices.length > 0 && (
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={actionId}>Action</Label>
          <select id={actionId} className={SELECT_CLASS} value={entry?.definition.id ?? ""} disabled={sender.busy}
            onChange={event => setChosen(event.target.value)}>
            {choices.map(item => (
              <option key={item.definition.id} value={item.definition.id}>
                {item.builtin ? item.definition.label : `${item.definition.label} (custom)`}
              </option>
            ))}
          </select>
          {definition?.description && <p className="text-sm text-muted-foreground">{definition.description}</p>}
        </div>
      )}
      {definition && (
        <>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={titleId}>Title</Label>
            <Input id={titleId} value={title} maxLength={200} disabled={sender.busy}
              onChange={event => setTitle(event.target.value)} />
          </div>
          {definition.parameters.map(parameter => (
            <ParameterField key={`${definition.id}:${parameter.name}`} parameter={parameter} definition={definition}
              values={values} known={known} links={draft.links ?? []} tasks={tasks} registry={types.registry}
              presentation={presentation} onChange={(value, object) => edit(parameter.name, value, object)} />
          ))}
          {swapLabel && (
            <div>
              <Button type="button" variant="outline" size="sm" disabled={sender.busy}
                onClick={() => setParams(current => ({ id: current.id, values: swap(definition, current.values) }))}>
                {`Swap ${swapLabel}`}
              </Button>
            </div>
          )}
          {graph && (
            <div className="flex flex-col gap-1.5">
              <Label htmlFor={dateId}>Source date</Label>
              <Input id={dateId} type="date" aria-label="Source date" max={today} value={sourceDate}
                disabled={sender.busy} aria-invalid={dateError ? true : undefined}
                onChange={event => setSourceDate(event.target.value)} />
              {dateError && <Alert>{dateError}</Alert>}
            </div>
          )}
          <ProposalSources value={proof} onChange={setProof} required={required} disabled={sender.busy} />
        </>
      )}
      {sender.error && <Alert>{sender.error}</Alert>}
      <Footer ready={ready} busy={sender.busy} onCancel={onCancel} onSubmit={submit} />
    </form>
  );
}

export function ProposalDialog({ draft, onClose, onSubmitted }: {
  readonly draft: ProposalDraft;
  readonly onClose: () => void;
  readonly onSubmitted?: ((receipt: ProposalReceipt) => void) | undefined;
}) {
  const api = useApi();
  const workspace = useWorkspaceVersion();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const send = (payload: ProposalPayload) => {
    if (busy) return;
    setBusy(true);
    setError("");
    submitProposal(api, payload)
      .then(receipt => {
        setBusy(false);
        announceProposal(receipt);
        onSubmitted?.(receipt);
        onClose();
      })
      .catch(async (cause: unknown) => {
        setError(await errorMessage(cause));
        setBusy(false);
      });
  };
  const sender: Sender = { busy, error, send };
  return (
    <Dialog open onOpenChange={open => { if (!open && !busy) onClose(); }}>
      <DialogContent className="max-h-[90vh] max-w-xl! overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Propose a change</DialogTitle>
          <DialogDescription>Nothing changes until an approver approves it.</DialogDescription>
        </DialogHeader>
        {draft.origin && (
          <p className="text-sm text-muted-foreground">{`From assistant answer · Turn ${draft.origin.sequence}`}</p>
        )}
        {workspace.error && <Alert>{workspace.error}</Alert>}
        {draft.pin
          ? <PinForm pin={draft.pin} draft={draft} version={workspace.version} sender={sender} onCancel={onClose} />
          : <ActionForm draft={draft} version={workspace.version} tasks={workspace.tasks} sender={sender}
            onCancel={onClose} />}
      </DialogContent>
    </Dialog>
  );
}
