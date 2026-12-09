import type { ActionTypeEntry, SourceDocument } from "./proposalContracts";
import type { AnswerOrigin, PinCandidate } from "./proposalDraft";
import { changesGraph } from "./proposalTypes";

export const SOURCE_DATE_FUTURE = "The source date can't be in the future";
export const SOURCE_DATE_EMPTY = "Enter the source date.";
export const QUOTE_NOT_FOUND = "That passage isn't in the document.";
export const QUOTE_EMPTY = "Copy the exact words from the document.";
export const PROOF_REQUIRED = "This action needs proof: choose a document and quote it.";
export const PROOF_MISSING = "That document could not be found.";

const two = (value: number) => String(value).padStart(2, "0");

export function localToday(now: Date = new Date()): string {
  return `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}`;
}

const DATE = /^\d{4}-\d{2}-\d{2}$/;

function isCalendarDate(value: string): boolean {
  const [year, month, day] = value.split("-").map(Number) as [number, number, number];
  const date = new Date(0);
  date.setUTCFullYear(year, month - 1, day);
  return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day;
}

export function sourceDateError(value: string, today: string): string {
  if (!DATE.test(value) || !isCalendarDate(value)) return SOURCE_DATE_EMPTY;
  return value > today ? SOURCE_DATE_FUTURE : "";
}

export type ProofState = {
  readonly open: boolean;
  readonly document: SourceDocument | null;
  readonly quote: string;
  readonly missing: boolean;
};

export const EMPTY_PROOF: ProofState = { open: false, document: null, quote: "", missing: false };

export type ProofStatus = "none" | "incomplete" | "bad-quote" | "ok";

export function proofStatus(proof: ProofState): ProofStatus {
  if (!proof.open || (!proof.document && !proof.quote && !proof.missing)) return "none";
  if (proof.missing || !proof.document || proof.quote.trim() === "") return "incomplete";
  return proof.document.content.includes(proof.quote) ? "ok" : "bad-quote";
}

export function proofReady(status: ProofStatus, required: boolean): boolean {
  return status === "ok" || (status === "none" && !required);
}

export type ProposalPayload = {
  readonly title: string;
  readonly action: string;
  readonly action_version: number | null;
  readonly target_id?: string;
  readonly parameters: Readonly<Record<string, string>>;
  readonly evidence_ids: readonly string[];
  readonly quote?: string;
  readonly property_selection?: {
    readonly assertion_id: string;
    readonly expected_object_version: number;
    readonly reason: string;
  };
  readonly source_date?: string;
  readonly origin?: { readonly kind: "assistant"; readonly conversation_id: string; readonly turn_id: string };
  readonly expected_version: number;
  readonly idempotency_key: string;
};

export function proofFields(proof: ProofState): { readonly evidence_ids: readonly string[]; readonly quote?: string } {
  return proofStatus(proof) === "ok" && proof.document
    ? { evidence_ids: [proof.document.id], quote: proof.quote }
    : { evidence_ids: [] };
}

export function proposalPayload(input: {
  readonly title: string;
  readonly entry: ActionTypeEntry;
  readonly parameters: Readonly<Record<string, string>>;
  readonly sourceDate: string;
  readonly proof: ProofState;
  readonly origin: AnswerOrigin | null;
  readonly expectedVersion: number;
  readonly idempotencyKey: string;
}): ProposalPayload {
  const { entry, origin } = input;
  return {
    title: input.title.trim(),
    action: entry.definition.id,
    action_version: entry.builtin ? null : entry.active_version,
    parameters: Object.fromEntries(Object.entries(input.parameters).filter(([, value]) => value)),
    ...proofFields(input.proof),
    ...(changesGraph(entry.definition) ? { source_date: input.sourceDate } : {}),
    ...(origin ? { origin: { kind: origin.kind, conversation_id: origin.conversation_id, turn_id: origin.turn_id } } : {}),
    expected_version: input.expectedVersion,
    idempotency_key: input.idempotencyKey,
  };
}

export function pinPayload(pin: PinCandidate, title: string, reason: string, expectedVersion: number,
  idempotencyKey: string): ProposalPayload {
  return {
    title: title.trim(),
    action: "select_property_value",
    action_version: null,
    target_id: pin.object_id,
    parameters: {},
    evidence_ids: pin.evidence_id ? [pin.evidence_id] : [],
    property_selection: {
      assertion_id: pin.assertion_id,
      expected_object_version: pin.object_version,
      reason: reason.trim(),
    },
    expected_version: expectedVersion,
    idempotency_key: idempotencyKey,
  };
}
