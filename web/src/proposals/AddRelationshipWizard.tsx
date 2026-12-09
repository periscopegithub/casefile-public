import { useEffect, useId, useState } from "react";
import type { Presentation } from "../api/contracts";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { usePresentation } from "../api/usePresentation";
import { entityPageSchema } from "../entities/entityContracts";
import type { EntityRow } from "../entities/entityContracts";
import { failureMessage, isAbort } from "../entities/entityRequests";
import { Button } from "../ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "../ui/dialog";
import { Input } from "../ui/input";
import { Label } from "../ui/label";
import { SELECT_CLASS } from "./ParameterField";
import type { ProposalReceipt, TypeRegistry } from "./proposalContracts";
import { localToday, proofStatus, sourceDateError } from "./proposalPayload";
import { ProposalSources } from "./ProposalSources";
import { announceProposal, submitProposal } from "./proposalToast";
import { FORM_FAILED, useDebounced, useTypeRegistry, useWorkspaceVersion } from "./useProposalData";
import { canAdvance, confirmLine, initialWizard, linkOptions, queryBody, selectTarget, wizardPayload } from "./wizardState";
import type { LinkOption, WizardState, WizardTarget } from "./wizardState";

const STEPS = { 1: "Select target type", 2: "Find the entity", 3: "Choose the relationship", 4: "Confirm" } as const;

function typeLabelOf(presentation: Presentation | null, registry: TypeRegistry | null) {
  return (typeId: string) => presentation?.object_types[typeId]?.label
    ?? registry?.object_types.find(item => item.id === typeId)?.label ?? typeId;
}

type Results = { readonly key: string; readonly items: readonly EntityRow[]; readonly error: string };

function TargetSearch({ from, typeId, query, onQuery, selected, onSelect, typeLabel, plural }: {
  readonly from: WizardTarget;
  readonly typeId: string;
  readonly query: string;
  readonly onQuery: (q: string) => void;
  readonly selected: WizardTarget | null;
  readonly onSelect: (target: WizardTarget) => void;
  readonly typeLabel: string;
  readonly plural: string;
}) {
  const api = useApi();
  const q = useDebounced(query);
  const body = JSON.stringify(queryBody(typeId, q));
  const [results, setResults] = useState<Results | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    api.post("entities/query", { json: JSON.parse(body) as unknown, signal: controller.signal }).json()
      .then(raw => {
        if (!controller.signal.aborted) setResults({ key: body, items: entityPageSchema.parse(raw).items, error: "" });
      })
      .catch(async (cause: unknown) => {
        if (controller.signal.aborted || isAbort(cause)) return;
        const error = await failureMessage(cause, FORM_FAILED);
        if (!controller.signal.aborted) setResults({ key: body, items: [], error });
      });
    return () => controller.abort();
  }, [api, body]);
  const current = results?.key === body ? results : null;
  const items = (current?.items ?? []).filter(item => item.id !== from.id);
  return (
    <div className="flex flex-col gap-2">
      <Input aria-label={`Search ${plural}`} placeholder={`Search ${plural}…`} value={query}
        onChange={event => onQuery(event.target.value)} />
      {!current && <p className="text-sm text-muted-foreground">Searching…</p>}
      {current?.error && <p role="alert" className="text-sm text-destructive">{current.error}</p>}
      {current && !current.error && !items.length && <p className="text-sm text-muted-foreground">No results found</p>}
      {items.length > 0 && (
        <ul className="flex max-h-64 flex-col gap-1 overflow-y-auto">
          {items.map(item => {
            const pressed = selected?.id === item.id;
            return (
              <li key={item.id}>
                <button type="button" aria-label={`Select ${item.name} (${typeLabel})`} aria-pressed={pressed}
                  className={`flex w-full items-center justify-between gap-2 rounded-md border px-3 py-2 text-left text-sm hover:bg-muted ${pressed ? "border-primary bg-muted" : "border-border"}`}
                  onClick={() => onSelect({ id: item.id, name: item.name, type_id: item.type_id })}>
                  <span className="text-foreground">{item.name}</span>
                  <span className="text-xs text-muted-foreground">{typeLabel}</span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

export function AddRelationshipWizard({ from, onClose, onSubmitted }: {
  readonly from: { readonly id: string; readonly name: string; readonly type_id: string };
  readonly onClose: () => void;
  readonly onSubmitted?: ((receipt: ProposalReceipt) => void) | undefined;
}) {
  const api = useApi();
  const targetId = useId();
  const dateId = useId();
  const { presentation } = usePresentation();
  const types = useTypeRegistry(true);
  const workspace = useWorkspaceVersion();
  const [today] = useState(() => localToday());
  const [state, setState] = useState<WizardState>(() => initialWizard(today));
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [key] = useState(() => crypto.randomUUID());
  const typeLabel = typeLabelOf(presentation, types.registry);
  const update = (changes: Partial<WizardState>) => setState(current => ({ ...current, ...changes }));
  const targetType = state.targetType ?? "";
  const options: LinkOption[] = state.targetType ? linkOptions(types.registry, presentation, from.type_id, targetType) : [];
  const dateError = sourceDateError(state.sourceDate, today);

  const chooseType = (typeId: string) => {
    if (typeId === state.targetType) return;
    setQuery("");
    update({ targetType: typeId || null, target: null, option: null });
  };
  const back = () => { if (state.step > 1) update({ step: (state.step - 1) as WizardState["step"] }); };
  const next = () => {
    if (canAdvance(state, today) && state.step < 4) update({ step: (state.step + 1) as WizardState["step"] });
  };
  const confirm = () => {
    if (busy || workspace.version === null || state.step !== 4) return;
    setBusy(true);
    setError("");
    submitProposal(api, wizardPayload(from, state, workspace.version, key))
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

  const optionEnds = (option: LinkOption) => option.direction === "forward"
    ? [typeLabel(from.type_id), typeLabel(targetType)] as const
    : [typeLabel(targetType), typeLabel(from.type_id)] as const;
  const status = proofStatus(state.proof);
  const plural = presentation?.object_types[targetType]?.plural ?? typeLabel(targetType);

  return (
    <Dialog open onOpenChange={open => { if (!open && !busy) onClose(); }}>
      <DialogContent className="max-h-[90vh] max-w-xl! overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Add relationship</DialogTitle>
          <DialogDescription>{`Step ${state.step} of 4 — ${STEPS[state.step]}`}</DialogDescription>
        </DialogHeader>
        <form className="flex flex-col gap-4" onSubmit={event => event.preventDefault()}>
          {types.error && <p role="alert" className="text-sm text-destructive">{types.error}</p>}
          {workspace.error && <p role="alert" className="text-sm text-destructive">{workspace.error}</p>}
          {state.step === 1 && (
            <div className="flex flex-col gap-1.5">
              <Label htmlFor={targetId}>Target type</Label>
              <select id={targetId} className={SELECT_CLASS} value={targetType}
                onChange={event => chooseType(event.target.value)}>
                <option value="">Choose target type</option>
                {Object.entries(presentation?.object_types ?? {}).map(([id, shown]) => (
                  <option key={id} value={id}>{shown.label}</option>
                ))}
              </select>
            </div>
          )}
          {state.step === 2 && state.targetType && (
            <TargetSearch from={from} typeId={state.targetType} query={query} onQuery={setQuery}
              selected={state.target} onSelect={target => setState(current => selectTarget(current, target))}
              typeLabel={typeLabel(state.targetType)} plural={plural} />
          )}
          {state.step === 3 && (
            <>
              {types.registry && !options.length && (
                <p className="text-sm text-muted-foreground">
                  {`No relationship type links ${typeLabel(from.type_id)} and ${typeLabel(targetType)}.`}
                </p>
              )}
              {options.length > 0 && (
                <ul className="flex flex-col gap-1">
                  {options.map(option => {
                    const [source, target] = optionEnds(option);
                    const pressed = state.option?.id === option.id && state.option.direction === option.direction;
                    return (
                      <li key={`${option.id}:${option.direction}`}>
                        <button type="button" aria-pressed={pressed}
                          aria-label={`Select relationship ${option.label} from ${source} to ${target}`}
                          className={`flex w-full flex-col items-start gap-0.5 rounded-md border px-3 py-2 text-left hover:bg-muted ${pressed ? "border-primary bg-muted" : "border-border"}`}
                          onClick={() => update({ option })}>
                          <span className="text-sm font-medium text-foreground">{option.label}</span>
                          <span className="text-xs text-muted-foreground">{`${source} —[${option.label}]→ ${target}`}</span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}
              <div className="flex flex-col gap-1.5">
                <Label htmlFor={dateId}>Source date</Label>
                <Input id={dateId} type="date" aria-label="Source date" max={today} value={state.sourceDate}
                  aria-invalid={dateError ? true : undefined} onChange={event => update({ sourceDate: event.target.value })} />
                {dateError && <p role="alert" className="text-sm text-destructive">{dateError}</p>}
              </div>
              <ProposalSources value={state.proof} onChange={proof => update({ proof })} required={false}
                disabled={busy} />
            </>
          )}
          {state.step === 4 && (
            <div className="flex flex-col gap-1.5 rounded-md border border-border bg-muted/30 p-3 text-sm">
              <p className="font-medium text-foreground">{confirmLine(from, state)}</p>
              <p className="text-muted-foreground">{`Source date: ${state.sourceDate}`}</p>
              <p className="text-muted-foreground">
                {status === "ok" && state.proof.document
                  ? `Proof: ${state.proof.document.title} — “${state.proof.quote}”` : "Proof: none"}
              </p>
            </div>
          )}
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          <DialogFooter>
            {state.step > 1 && <Button type="button" variant="ghost" disabled={busy} onClick={back}>Back</Button>}
            {state.step < 4 && (
              <Button type="button" disabled={!canAdvance(state, today)} onClick={next}>Next</Button>
            )}
            {state.step === 4 && (
              <Button type="button" disabled={busy || workspace.version === null} onClick={confirm}>
                {busy ? "Sending…" : "Confirm"}
              </Button>
            )}
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
