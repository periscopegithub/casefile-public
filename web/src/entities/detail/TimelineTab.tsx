import { Link } from "react-router";
import { ArrowLeft, ArrowRight, Minus } from "lucide-react";
import type { Presentation } from "../../api/contracts";
import { href } from "../../router/routes";
import { Badge } from "../../ui/badge";
import { Button } from "../../ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "../../ui/card";
import { Skeleton } from "../../ui/skeleton";
import type { TimelineItem } from "./detailContracts";
import type { DetailStatus } from "./detailView";
import { TRUNCATED } from "./RelationshipPanel";
import { typeLook } from "./relationshipGroups";

export function TimelineTab({ items, truncated, status, error, presentation, onRetry }: {
  readonly items: readonly TimelineItem[];
  readonly truncated: boolean;
  readonly status: DetailStatus;
  readonly error: string;
  readonly presentation: Presentation | null;
  readonly onRetry: () => void;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Timeline</CardTitle>
      </CardHeader>
      <CardContent>
        {status === "loading" && (
          <div className="space-y-2" aria-busy="true" aria-label="Loading timeline">
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-3/4" />
          </div>
        )}
        {status === "error" && (
          <div className="flex flex-col items-start gap-3">
            <p role="alert" className="text-sm text-destructive">{error}</p>
            <Button variant="outline" size="sm" onClick={onRetry}>Retry</Button>
          </div>
        )}
        {status === "ready" && items.length === 0 && (
          <p className="text-sm text-muted-foreground">No timeline events yet</p>
        )}
        {status === "ready" && items.length > 0 && (
          <ul className="space-y-3">
            {items.map(item => {
              const Arrow = item.direction === "outgoing" ? ArrowRight : item.direction === "incoming" ? ArrowLeft : Minus;
              return (
                <li key={item.link_id} data-link-id={item.link_id}
                  className="flex items-center justify-between gap-4 border-b border-border pb-2 last:border-0">
                  <div className="flex min-w-0 flex-wrap items-center gap-2 text-sm">
                    <Badge variant="outline" className="text-xs">{item.label}</Badge>
                    <Arrow className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
                    <Link to={href("entity", { typeId: item.other.type_id, objectId: item.other.id })}
                      className="font-medium text-foreground hover:underline">
                      {item.other.name}
                    </Link>
                    <span className="text-muted-foreground">{typeLook(presentation, item.other.type_id).label}</span>
                    <span className="text-xs text-muted-foreground">{item.source_label}</span>
                  </div>
                  <span className="shrink-0 text-xs text-muted-foreground">{item.date ?? ""}</span>
                </li>
              );
            })}
          </ul>
        )}
        {status === "ready" && truncated && <p className="mt-3 text-xs text-muted-foreground">{TRUNCATED}</p>}
      </CardContent>
    </Card>
  );
}
