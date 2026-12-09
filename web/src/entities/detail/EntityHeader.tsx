import { Link } from "react-router";
import { ChevronRight, Network, Pencil, Plus } from "lucide-react";
import type { Presentation } from "../../api/contracts";
import { href } from "../../router/routes";
import { typeIcon } from "../../shell/typeIcons";
import { Badge } from "../../ui/badge";
import { Button, buttonVariants } from "../../ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "../../ui/tooltip";
import type { EntityDetail } from "./detailContracts";
import { typeLook } from "./relationshipGroups";

export function EntityHeader({ detail, presentation, onProposeChange, onProposeEntity }: {
  readonly detail: EntityDetail;
  readonly presentation: Presentation | null;
  readonly onProposeChange: () => void;
  readonly onProposeEntity: () => void;
}) {
  const { object } = detail;
  const look = typeLook(presentation, object.type_id, detail.definition.label);
  const Icon = typeIcon(look.icon);

  return (
    <header className="flex flex-col gap-4">
      <nav aria-label="Breadcrumb" className="flex items-center gap-2">
        <ol className="flex items-center gap-1.5 text-sm text-muted-foreground">
          <li>
            <Link to={href("entities")} className="transition-colors hover:text-foreground">Entities</Link>
          </li>
          <li aria-hidden="true"><ChevronRight className="size-3.5" /></li>
          <li>
            <Link to={href("entities", { type: object.type_id })} className="transition-colors hover:text-foreground">
              {look.label}
            </Link>
          </li>
          <li aria-hidden="true"><ChevronRight className="size-3.5" /></li>
          <li><span aria-current="page" className="font-normal text-foreground">{object.name}</span></li>
        </ol>
        <Tooltip>
          <TooltipTrigger render={<Button variant="ghost" size="icon-sm" aria-label={`Propose a new ${look.label}`}
            onClick={onProposeEntity} />}>
            <Plus className="size-3.5" aria-hidden="true" />
          </TooltipTrigger>
          <TooltipContent>Propose a new entity</TooltipContent>
        </Tooltip>
      </nav>
      <div className="flex items-center justify-between gap-4">
        <div className="flex min-w-0 items-center gap-3">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full"
            style={{ backgroundColor: `${look.color}20` }}>
            <Icon className="size-5" style={{ color: look.color }} aria-hidden="true" />
          </div>
          <h1 className="truncate text-xl font-semibold">{object.name}</h1>
          <Badge variant="secondary">{look.label}</Badge>
          {detail.type_status !== "active" && <Badge variant="outline">{detail.type_status}</Badge>}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Button variant="outline" size="sm" onClick={onProposeChange}>
            <Pencil className="mr-1 size-3.5" aria-hidden="true" />
            Propose change
          </Button>
          <Link to={href("graph", { seed: [object.id] })} className={buttonVariants({ variant: "outline", size: "sm" })}>
            <Network className="mr-1 size-3.5" aria-hidden="true" />
            Open in Graph
          </Link>
        </div>
      </div>
    </header>
  );
}
