import { Link } from "react-router";
import type { Presentation } from "../api/contracts";
import { href } from "../router/routes";
import type { Citation, ProposedChanges } from "./proposalContracts";

const HEADINGS = { pending: "On approval", approved: "Applied on approval", rejected: "Not applied" } as const;

export function ProposalChanges({ changes, citation, status, presentation, names = {} }: {
  readonly changes: ProposedChanges | null;
  readonly citation: Citation | null;
  readonly status: "pending" | "approved" | "rejected";
  readonly presentation: Presentation | null;
  readonly names?: Readonly<Record<string, string>> | undefined;
}) {
  const created = new Map((changes?.objects ?? []).map(object => [object.id, object.name]));
  const name = (id: string) => created.get(id) ?? names[id] ?? id;
  const typeLabel = (id: string) => presentation?.object_types[id]?.label ?? id;
  const linkLabel = (id: string) => presentation?.link_types[id]?.label ?? id;
  const items = [
    ...(changes?.objects ?? []).map(object => `Create ${typeLabel(object.type_id)} “${object.name}”`),
    ...(changes?.links ?? []).map(link =>
      `Link ${name(link.source_id)} → ${name(link.target_id)} as ${linkLabel(link.type_id)}`),
    ...(changes?.retire ?? []).map(link =>
      `Retire ${linkLabel(link.type_id)}: ${name(link.source_id)} → ${name(link.target_id)}`),
    ...(changes?.tasks ?? []).map(task => `Create task “${task}”`),
    ...(changes?.type_change
      ? [`Change the ${changes.type_change.type_kind} type ${changes.type_change.type_id}`] : []),
  ];
  if (!items.length && !citation) return null;
  return (
    <div className="flex flex-col gap-2 text-sm">
      {items.length > 0 && (
        <>
          <h4 className="text-xs font-medium text-muted-foreground">{HEADINGS[status]}</h4>
          <ul className="flex list-disc flex-col gap-1 pl-5">
            {items.map((item, index) => <li key={`${index}:${item}`}>{item}</li>)}
          </ul>
        </>
      )}
      {citation && (
        <figure className="flex flex-col gap-1 rounded-md border border-border bg-muted/30 p-3">
          <blockquote className="text-foreground italic">{citation.quote}</blockquote>
          <figcaption className="text-xs text-muted-foreground">
            <Link className="text-primary underline-offset-4 hover:underline"
              to={href("source", { evidenceId: citation.evidence_id })}>Open source document</Link>
            {` · ${citation.locator}`}
          </figcaption>
        </figure>
      )}
    </div>
  );
}
