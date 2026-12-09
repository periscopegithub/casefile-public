import { useState } from "react";
import { Link } from "react-router";
import { ArrowLeft, ArrowRight, Link2Off, Minus, Plus, Unlink } from "lucide-react";
import type { Presentation } from "../../api/contracts";
import { href } from "../../router/routes";
import { typeIcon } from "../../shell/typeIcons";
import { Badge } from "../../ui/badge";
import { Button } from "../../ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "../../ui/card";
import { Label } from "../../ui/label";
import { Skeleton } from "../../ui/skeleton";
import { Tooltip, TooltipContent, TooltipTrigger } from "../../ui/tooltip";
import type { TimelineItem } from "./detailContracts";
import type { DetailStatus } from "./detailView";
import { labelOptions, relationshipGroups } from "./relationshipGroups";

export const TRUNCATED = "Showing the first 500 relationships.";
const ALL = "";
const SELECT = "h-8 w-36 max-w-full rounded-md border border-input bg-transparent px-2 text-sm text-foreground";

function Direction({ direction }: { readonly direction: TimelineItem["direction"] }) {
  const Icon = direction === "outgoing" ? ArrowRight : direction === "incoming" ? ArrowLeft : Minus;
  return <Icon className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />;
}

function AddButton({ onAdd }: { readonly onAdd: () => void }) {
  return (
    <Button variant="outline" size="sm" className="w-full" onClick={onAdd}>
      <Plus className="mr-1 size-3.5" aria-hidden="true" />
      Add relationship
    </Button>
  );
}

export function RelationshipPanel({ items, truncated, status, error, presentation, onAdd, onRetire, onRetry }: {
  readonly items: readonly TimelineItem[];
  readonly truncated: boolean;
  readonly status: DetailStatus;
  readonly error: string;
  readonly presentation: Presentation | null;
  readonly onAdd: () => void;
  readonly onRetire: (item: TimelineItem) => void;
  readonly onRetry: () => void;
}) {
  const [filter, setFilter] = useState(ALL);
  const labels = labelOptions(items);
  const label = labels.includes(filter) ? filter : ALL;
  const groups = relationshipGroups(items, presentation, label === ALL ? null : label);
  const ready = status === "ready";
  const title = ready && items.length > 0 ? `Relationships (${items.length})` : "Relationships";

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle>{title}</CardTitle>
          {ready && labels.length >= 2 && (
            <div className="flex min-w-0 items-center gap-2">
              <Label htmlFor="relationship-label-filter" className="sr-only">Filter relationships by label</Label>
              <select id="relationship-label-filter" className={SELECT} value={label}
                onChange={event => setFilter(event.target.value)}>
                <option value={ALL}>All labels</option>
                {labels.map(option => <option key={option} value={option}>{option}</option>)}
              </select>
            </div>
          )}
        </div>
      </CardHeader>
      <CardContent>
        {status === "loading" && (
          <div className="space-y-2" aria-busy="true" aria-label="Loading relationships">
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-3/4" />
            <Skeleton className="h-4 w-5/6" />
          </div>
        )}
        {status === "error" && (
          <div className="flex flex-col items-start gap-3">
            <p role="alert" className="text-sm text-destructive">{error}</p>
            <Button variant="outline" size="sm" onClick={onRetry}>Retry</Button>
          </div>
        )}
        {ready && items.length === 0 && (
          <div className="flex flex-col items-center justify-center gap-3 py-8">
            <Link2Off className="size-10 text-muted-foreground" aria-hidden="true" />
            <p className="text-sm text-muted-foreground">No relationships yet</p>
            <AddButton onAdd={onAdd} />
          </div>
        )}
        {ready && items.length > 0 && (
          <>
            <div className="max-h-[500px] overflow-y-auto">
              <div className="space-y-4">
                {groups.map(group => {
                  const Icon = typeIcon(group.icon);
                  return (
                    <section key={group.typeId} aria-label={group.label}>
                      <div className="mb-2 flex items-center gap-2">
                        <Icon className="size-4" style={{ color: group.color }} aria-hidden="true" />
                        <span className="text-sm font-medium">{group.label}</span>
                        <Badge variant="secondary" className="text-xs">{group.items.length}</Badge>
                      </div>
                      <ul className="space-y-1">
                        {group.items.map(item => (
                          <li key={item.link_id} data-link-id={item.link_id} data-direction={item.direction}
                            className="group flex items-center justify-between gap-2 rounded-md px-2 py-1.5 hover:bg-muted/50">
                            <div className="flex min-w-0 flex-wrap items-center gap-2">
                              <Direction direction={item.direction} />
                              <Link to={href("entity", { typeId: item.other.type_id, objectId: item.other.id })}
                                className="text-sm font-medium text-foreground hover:underline">
                                {item.other.name}
                              </Link>
                              <Badge variant="outline" className="text-xs"
                                style={{ borderColor: group.color, color: group.color }}>
                                {group.label}
                              </Badge>
                              <span className="text-xs text-muted-foreground">{item.label}</span>
                              <span className="text-xs text-muted-foreground">{item.source_label}</span>
                            </div>
                            <Tooltip>
                              <TooltipTrigger render={<Button variant="ghost" size="icon-xs"
                                aria-label={`Propose retiring ${item.label} with ${item.other.name}`}
                                className="opacity-0 transition-opacity group-hover:opacity-100 focus-visible:opacity-100"
                                onClick={() => onRetire(item)} />}>
                                <Unlink className="size-3.5" aria-hidden="true" />
                              </TooltipTrigger>
                              <TooltipContent>Propose retiring…</TooltipContent>
                            </Tooltip>
                          </li>
                        ))}
                      </ul>
                    </section>
                  );
                })}
              </div>
            </div>
            {truncated && <p className="mt-3 text-xs text-muted-foreground">{TRUNCATED}</p>}
            <div className="mt-3 border-t border-border pt-3">
              <AddButton onAdd={onAdd} />
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}
