import { Link } from "react-router";
import { href } from "../router/routes";
import { Badge } from "../ui/badge";
import { STATUS_LABELS } from "./hypothesesContracts";
import type { Hypothesis } from "./hypothesesContracts";

function SourceList({ ids, titles, heading, none }: {
  readonly ids: readonly string[]; readonly titles: ReadonlyMap<string, string>; readonly heading: string;
  readonly none: string;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <h3 className="text-sm font-semibold">{heading}</h3>
      {ids.length ? (
        <ul className="flex flex-col gap-1 text-sm">
          {ids.map(id => {
            const title = titles.get(id) ?? id;
            return (
              <li key={id}>
                <Link to={href("source", { evidenceId: id })} aria-label={`Open source document ${title}`}
                  className="text-primary underline-offset-4 hover:underline">{title}</Link>
              </li>
            );
          })}
        </ul>
      ) : <p className="text-sm text-muted-foreground">{none}</p>}
    </div>
  );
}

export function HypothesisCard({ hypothesis, titles }: {
  readonly hypothesis: Hypothesis; readonly titles: ReadonlyMap<string, string>;
}) {
  return (
    <article aria-label={`Hypothesis ${hypothesis.title}`}
      className="flex flex-col gap-3 rounded-lg border border-border bg-card p-5">
      <Badge variant="secondary">{hypothesis.id} · {STATUS_LABELS[hypothesis.status]}</Badge>
      <h2 className="text-base font-semibold">{hypothesis.title}</h2>
      <p className="text-sm">{hypothesis.statement}</p>
      <div className="grid grid-cols-2 gap-6">
        <SourceList ids={hypothesis.supporting} titles={titles} heading="Supporting sources"
          none="No supporting source recorded." />
        <SourceList ids={hypothesis.contradicting} titles={titles} heading="Contradicting sources"
          none="No contradicting source recorded. This is not proof." />
      </div>
    </article>
  );
}
