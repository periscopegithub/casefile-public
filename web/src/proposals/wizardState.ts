import type { Presentation } from "../api/contracts";
import type { TypeRegistry } from "./proposalContracts";
import { cutTitle } from "./proposalDraft";
import { EMPTY_PROOF, proofFields, proofReady, proofStatus, sourceDateError } from "./proposalPayload";
import type { ProofState, ProposalPayload } from "./proposalPayload";

export type WizardQueryBody = {
  readonly type_id: string;
  readonly q: string;
  readonly sort: null;
  readonly order: "asc";
  readonly page: 1;
  readonly per_page: 10;
};

export function queryBody(typeId: string, q: string): WizardQueryBody {
  return { type_id: typeId, q: q.trim(), sort: null, order: "asc", page: 1, per_page: 10 };
}

export type LinkOption = {
  readonly id: string;
  readonly label: string;
  readonly direction: "forward" | "reverse";
  readonly directional: boolean;
};
export type WizardTarget = { readonly id: string; readonly name: string; readonly type_id: string };
export type WizardState = {
  readonly step: 1 | 2 | 3 | 4;
  readonly targetType: string | null;
  readonly target: WizardTarget | null;
  readonly option: LinkOption | null;
  readonly sourceDate: string;
  readonly proof: ProofState;
};

export function initialWizard(today: string): WizardState {
  return { step: 1, targetType: null, target: null, option: null, sourceDate: today, proof: EMPTY_PROOF };
}

export function selectTarget(state: WizardState, target: WizardTarget): WizardState {
  return state.target?.id === target.id ? { ...state, target } : { ...state, target, option: null };
}

export function linkOptions(registry: TypeRegistry | null, presentation: Presentation | null, fromType: string,
  toType: string): LinkOption[] {
  const active = (registry?.link_types ?? []).filter(item => item.status === "active");
  const label = (id: string, fallback: string) => presentation?.link_types[id]?.label ?? fallback;
  const holds = (pairs: readonly { readonly source: string; readonly target: string }[], source: string, target: string) =>
    pairs.some(pair => pair.source === source && pair.target === target);
  const options: LinkOption[] = [];
  for (const item of active) {
    const { allowed_pairs: pairs, directional } = item.definition;
    if (holds(pairs, fromType, toType)) {
      options.push({ id: item.id, label: label(item.id, item.label), direction: "forward", directional });
    }
  }
  for (const item of active) {
    const { allowed_pairs: pairs, directional } = item.definition;
    if (!options.some(option => option.id === item.id) && holds(pairs, toType, fromType)) {
      options.push({ id: item.id, label: label(item.id, item.label), direction: "reverse", directional });
    }
  }
  return active.flatMap(item => options.filter(option => option.id === item.id));
}

export function canAdvance(state: WizardState, today: string): boolean {
  switch (state.step) {
    case 1: return state.targetType !== null;
    case 2: return state.target !== null;
    case 3: return state.option !== null && !sourceDateError(state.sourceDate, today)
      && proofReady(proofStatus(state.proof), false);
    case 4: return false;
  }
}

export function endpoints(from: WizardTarget, state: WizardState): readonly [WizardTarget, WizardTarget] {
  const target = state.target ?? from;
  return state.option?.direction === "reverse" ? [target, from] : [from, target];
}

export function confirmLine(from: WizardTarget, state: WizardState): string {
  const [a, b] = endpoints(from, state);
  return `${a.name} —[${state.option?.label ?? ""}]→ ${b.name}`;
}

export function wizardPayload(from: WizardTarget, state: WizardState, expectedVersion: number,
  idempotencyKey: string): ProposalPayload {
  const [a, b] = endpoints(from, state);
  const option = state.option;
  return {
    title: cutTitle(`${a.name} ${option?.label ?? ""} ${b.name}`),
    action: "create_link",
    action_version: null,
    parameters: { link_type: option?.id ?? "", source: a.id, target: b.id },
    ...proofFields(state.proof),
    source_date: state.sourceDate,
    expected_version: expectedVersion,
    idempotency_key: idempotencyKey,
  };
}
