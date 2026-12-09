import type { MouseEvent } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { Link } from "react-router";
import { GatedButton } from "../data/GatedButton";
import { cn } from "../lib/utils";
import { href } from "../router/routes";
import { Button } from "../ui/button";
import type { TeamView } from "./adminContracts";
import { ADD_UNDER_REMOVED, REMOVED_TEAM_LOCKED, collapseLabel, expandLabel, memberCount } from "./adminText";
import { FunctionBadge } from "./FunctionBadge";
import type { TreeRow } from "./orgTree";

export function OrgTreeRow({ row, expanded, selected, isRoot, onToggle, onSelect, onAdd, onEdit, onRemove }: {
  readonly row: TreeRow; readonly expanded: boolean; readonly selected: boolean; readonly isRoot: boolean;
  readonly onToggle: () => void; readonly onSelect: () => void; readonly onAdd: (team: TeamView) => void;
  readonly onEdit: (team: TeamView) => void; readonly onRemove: (team: TeamView) => void;
}) {
  const { team, level } = row;
  const hasChildren = team.children.length > 0;
  const select = (event: MouseEvent<HTMLDivElement>) => {
    if (event.target instanceof Element && event.target.closest("a, button")) return;
    onSelect();
  };
  return (
    <div role="treeitem" aria-level={level} aria-selected={selected}
      {...(hasChildren ? { "aria-expanded": expanded } : {})} onClick={select}
      style={{ paddingLeft: `${(level - 1) * 20}px` }}
      className={cn("flex cursor-default items-center gap-3 rounded-md border border-transparent py-1.5 pr-2",
        selected ? "border-border bg-muted" : "hover:bg-muted/50")}>
      <span className="flex size-6 shrink-0 items-center justify-center">
        {hasChildren && (
          <Button type="button" variant="ghost" size="icon-xs" aria-label={expanded ? collapseLabel(team.label)
            : expandLabel(team.label)} onClick={onToggle}>
            {expanded ? <ChevronDown aria-hidden="true" /> : <ChevronRight aria-hidden="true" />}
          </Button>
        )}
      </span>
      <Link to={href("team", { teamId: team.id })}
        className={cn("text-sm font-medium underline-offset-4 hover:underline",
          team.removed ? "text-muted-foreground" : "text-foreground")}>
        {team.label}
      </Link>
      <FunctionBadge value={team.function} />
      <span className="text-xs text-muted-foreground">{memberCount(team.active_members)}</span>
      <span className="ml-auto flex items-center gap-2">
        {team.removed
          ? <GatedButton label="Add child Team" reason={ADD_UNDER_REMOVED} variant="outline" size="sm" />
          : <Button type="button" variant="outline" size="sm" onClick={() => onAdd(team)}>Add child Team</Button>}
        {team.removed
          ? <GatedButton label="Edit" reason={REMOVED_TEAM_LOCKED} variant="outline" size="sm" />
          : <Button type="button" variant="outline" size="sm" onClick={() => onEdit(team)}>Edit</Button>}
        {!isRoot && (team.remove_refusal === null
          ? <Button type="button" variant="destructive" size="sm" onClick={() => onRemove(team)}>Remove</Button>
          : <GatedButton label="Remove" reason={team.remove_refusal} variant="destructive" size="sm" />)}
      </span>
    </div>
  );
}
