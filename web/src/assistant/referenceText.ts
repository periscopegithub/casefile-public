import {z} from 'zod';
import type {AnalyticalReference, AnalyticalResult} from './analyticalContracts';
import type {Run} from './runContracts';

type Investigation = NonNullable<Run['result']>;
type Citation = Investigation['findings'][number]['citations'][number];
export const separationNotice = 'Source quotes and calculated values below are supplied by the server. They are separate from the model’s interpretation.';
export function referenceLabel(reference: AnalyticalReference, number: number): string {
  const prefix = `Reference ${number}`;
  switch (reference.kind) {
    case 'evidence': return `${prefix} · Evidence · ${reference.locator}`;
    case 'source': return `${prefix} · Source row ${reference.row_number}`;
    case 'summary': return `${prefix} · Calculated summary · ${reference.measure}`;
    case 'comparison': return `${prefix} · ${reference.measure} comparison`;
  }
}
export function unitLabel(reference: Extract<AnalyticalReference, {kind: 'summary' | 'comparison'}>, value: string | number | null): string {
  const rows = Math.abs(Number(value)) === 1 ? 'row' : 'rows';
  const unit = reference.unit === 'minor_units' ? 'minor units' : reference.unit === 'count' ? rows : reference.unit;
  return `${unit}${reference.currency ? ` · ${reference.currency}` : ''}`;
}
const groupKeySchema = z.array(z.strictObject({property: z.string(), kind: z.enum(['missing', 'null', 'string', 'boolean', 'number']), value: z.union([z.string(), z.boolean(), z.null()])}));
export function groupLabel(raw: string): string {
  try {
    const value: unknown = JSON.parse(raw), keys = groupKeySchema.safeParse(value);
    if (!keys.success) return raw;
    if (!keys.data.length) return 'All rows';
    return keys.data.map(key => `${key.property}: ${key.kind === 'missing' ? 'Missing' : key.kind === 'null' ? 'Null' : key.value === '' ? 'Empty string' : String(key.value)}`).join(' · ');
  } catch {return raw;}
}
export function referencePreview(reference: AnalyticalReference): {readonly locator: string; readonly value: string} {
  switch (reference.kind) {
    case 'evidence': case 'source': return {locator: reference.locator, value: reference.quote};
    case 'summary': return {locator: `Group ${reference.group_index + 1} · ${groupLabel(reference.group_key)}`,
      value: `${reference.measure}: ${reference.value ?? 'No numeric value'} ${unitLabel(reference, reference.value)}`};
    case 'comparison': return {locator: groupLabel(reference.group_key),
      value: `${reference.measure}: ${reference.earlier ?? 'No value'} → ${reference.later ?? 'No value'} · delta ${reference.difference ?? 'Not comparable'} ${unitLabel(reference, reference.difference)}`};
  }
}
const markers = (text: string) => [...text.matchAll(/\[\[([^\]]+)\]\]/g)].flatMap(match => match[1] ? [match[1]] : []);
export function citedReferences(result: AnalyticalResult): readonly AnalyticalReference[] {
  const ids = new Set([...result.claims.flatMap(claim => claim.reference_ids),
    ...[result.interpretation, ...result.claims.map(claim => claim.interpretation), ...result.limitations].flatMap(markers)]);
  return result.references.filter(reference => ids.has(reference.id));
}
const citationId = (citation: Citation) => JSON.stringify([citation.evidence_id, citation.locator, citation.quote]);
export function evidenceReferences(result: Investigation): readonly Extract<AnalyticalReference, {kind: 'evidence'}>[] {
  return [...new Map(result.findings.flatMap(finding => finding.citations).map(citation => {
    const id = citationId(citation);
    return [id, {kind: 'evidence' as const, id, ...citation}];
  })).values()];
}
// Keys stay array indexes, which saved source tabs store as referenceIndex; entries iterate in number order.
export function citationNumbers(result: AnalyticalResult | Investigation): ReadonlyMap<number, number> {
  const [references, order]: readonly [readonly AnalyticalReference[], readonly string[]] = 'findings' in result
    ? [evidenceReferences(result), result.findings.flatMap(finding => finding.citations.map(citationId))]
    : [citedReferences(result), [...markers(result.interpretation),
      ...result.claims.flatMap(claim => [...markers(claim.interpretation), ...claim.reference_ids]), ...result.limitations.flatMap(markers)]];
  const numbers = new Map<number, number>();
  for (const id of order) {
    const index = references.findIndex(reference => reference.id === id);
    if (index >= 0 && !numbers.has(index)) numbers.set(index, numbers.size + 1);
  }
  return numbers;
}
export function citationNumber(run: Pick<Run, 'analytical_result' | 'result'> | undefined, index: number): number {
  const result = run?.analytical_result ?? run?.result;
  return (result ? citationNumbers(result).get(index) : undefined) ?? index + 1;
}
export type DraftSources = {readonly evidenceIds: readonly string[]; readonly quote?: string};
// A proposal takes at most 20 sources. Only evidence citations become sources; the first one by number is quoted.
export function draftSources(references: readonly AnalyticalReference[], numbers: ReadonlyMap<number, number>,
  indexes: readonly number[]): DraftSources {
  const cited = [...new Set(indexes)].filter(index => index >= 0)
    .sort((a, b) => (numbers.get(a) ?? Infinity) - (numbers.get(b) ?? Infinity))
    .flatMap(index => {const reference = references[index]; return reference?.kind === 'evidence' ? [reference] : [];});
  const evidenceIds = [...new Set(cited.map(reference => reference.evidence_id))].slice(0, 20);
  return cited[0] ? {evidenceIds, quote: cited[0].quote} : {evidenceIds};
}
