import type { JSX } from "react";
import { Link } from "react-router";
import { ArrowRight } from "lucide-react";
import type { Presentation } from "../api/contracts";
import { href } from "../router/routes";
import type { CompareEntity, ComparePair } from "./entityContracts";
import { typeLook } from "./CompareTable";

function EntityLink({ entity, presentation }: {
  readonly entity: CompareEntity;
  readonly presentation: Presentation | null;
}) {
  return (
    <Link
      to={href("entity", { typeId: entity.type_id, objectId: entity.id })}
      className="inline-flex items-baseline gap-1.5 text-sm text-foreground hover:underline"
    >
      {entity.name}
      <span className="text-xs text-muted-foreground">{typeLook(presentation, entity.type_id).label}</span>
    </Link>
  );
}

function ShortestPath({ pair, presentation }: { readonly pair: ComparePair; readonly presentation: Presentation | null }) {
  const path = pair.paths[0];
  if (pair.status === "no_path" || (pair.status === "found" && !path)) {
    return <p className="text-sm text-muted-foreground">No path within 6 hops.</p>;
  }
  if (pair.status === "limit_reached" || !path) {
    return <p className="text-sm text-muted-foreground">The path search stopped at its limit before finding a path.</p>;
  }
  const hops = path.link_ids.length;
  return (
    <>
      <p className="text-sm text-muted-foreground">{`${hops} ${hops === 1 ? "hop" : "hops"}`}</p>
      <ol aria-label="Shortest path" className="flex flex-wrap items-center gap-2">
        {path.objects.map((entity, index) => (
          <li key={`${entity.id}-${index}`} className="flex items-center gap-2">
            {index > 0 && <ArrowRight className="size-4 text-muted-foreground" aria-hidden="true" />}
            <EntityLink entity={entity} presentation={presentation} />
          </li>
        ))}
      </ol>
    </>
  );
}

export function ComparePairSection({ pair, presentation }: {
  readonly pair: ComparePair;
  readonly presentation: Presentation | null;
}): JSX.Element {
  return (
    <section aria-labelledby="compare-pair-heading" className="flex flex-col gap-3 rounded-lg border border-border bg-card p-4">
      <h2 id="compare-pair-heading" className="font-heading text-lg font-semibold text-foreground">
        Paths and common neighbours
      </h2>
      <div className="flex flex-col gap-2">
        <h3 className="text-sm font-semibold text-foreground">Shortest path</h3>
        <ShortestPath pair={pair} presentation={presentation} />
      </div>
      <div className="flex flex-col gap-2">
        <h3 className="text-sm font-semibold text-foreground">Common neighbours</h3>
        {pair.common_neighbours.length === 0
          ? <p className="text-sm text-muted-foreground">No common neighbours.</p>
          : (
            <ul aria-label="Common neighbours" className="flex flex-col gap-1">
              {pair.common_neighbours.map(entity => (
                <li key={entity.id}><EntityLink entity={entity} presentation={presentation} /></li>
              ))}
            </ul>
          )}
        {pair.common_truncated && (
          <p className="text-xs text-muted-foreground">Showing the first 100 common neighbours.</p>
        )}
      </div>
    </section>
  );
}
