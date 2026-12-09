import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router";
import { ChevronDown, ChevronRight, Database, Menu, Pin, PinOff } from "lucide-react";
import { useSession } from "../api/session";
import { usePresentation } from "../api/usePresentation";
import { href } from "../router/routes";
import { cn } from "../lib/utils";
import { Button } from "../ui/button";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "../ui/hover-card";
import { Separator } from "../ui/separator";
import { Tooltip, TooltipContent, TooltipTrigger } from "../ui/tooltip";
import { adminItems, groupTypes, isActive, mainItems } from "./navigation";
import type { NavItem, TypeGroup } from "./navigation";
import { readSidebarPinned, writeSidebarPinned } from "./panePrefs";
import { typeIcon } from "./typeIcons";

const COLLAPSE_DELAY_MS = 300;
const activeClass = "border-l-[3px] border-primary bg-muted text-foreground";
const idleClass = "text-muted-foreground hover:bg-muted hover:text-foreground";

function TypeLinks({ groups, activeType, compact }: {
  readonly groups: readonly TypeGroup[]; readonly activeType: string | null; readonly compact: boolean;
}) {
  return groups.map(group => (
    <div key={group.category}>
      <div className={cn("pb-1 font-semibold tracking-widest text-muted-foreground uppercase",
        compact ? "px-2 pt-2 text-[10px]" : "px-4 pt-3 text-[11px]")}>
        {group.heading}
      </div>
      {group.types.map(({ id, presentation }) => {
        const Icon = typeIcon(presentation.icon);
        const active = activeType === id;
        return (
          <Link key={id} to={href("entities", { type: id })} aria-current={active ? "page" : undefined}
            className={cn("flex items-center gap-2 text-sm", compact ? "rounded px-2 py-1" : "h-9 pr-4 pl-8",
              active ? activeClass : idleClass)}>
            <Icon className="size-4" style={{ color: presentation.color }} aria-hidden="true" />
            <span className="leading-snug">{presentation.plural}</span>
          </Link>
        );
      })}
    </div>
  ));
}

export function Sidebar() {
  const { pathname, search } = useLocation();
  const { session } = useSession();
  const { presentation } = usePresentation();
  const [pinned, setPinned] = useState(readSidebarPinned);
  const [expanded, setExpanded] = useState(false);
  const [entitiesOpen, setEntitiesOpen] = useState(true);
  const leaveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => {
    if (leaveTimer.current) clearTimeout(leaveTimer.current);
  }, []);
  const hasTeam = session.team !== null;
  const collapsed = !pinned && !expanded;
  const groups = hasTeam ? groupTypes(presentation) : [];
  const entitiesActive = pathname === "/entities";
  const activeType = entitiesActive ? new URLSearchParams(search).get("type") : null;
  const admin = adminItems(session);

  function cancelCollapse() {
    if (leaveTimer.current) clearTimeout(leaveTimer.current);
    leaveTimer.current = null;
  }
  function togglePin() {
    const next = !pinned;
    setPinned(next);
    writeSidebarPinned(next);
    if (!next) setExpanded(true);
  }

  function renderItem(item: NavItem) {
    const Icon = item.icon;
    const active = isActive(pathname, item.href);
    if (collapsed)
      return (
        <Tooltip key={item.name}>
          <TooltipTrigger render={<Link to={item.href} aria-label={item.label} aria-current={active ? "page" : undefined}
            className={cn("flex h-9 items-center justify-center", active ? activeClass : idleClass)} />}>
            <Icon className="size-5" aria-hidden="true" />
          </TooltipTrigger>
          <TooltipContent side="right">{item.label}</TooltipContent>
        </Tooltip>
      );
    return (
      <Link key={item.name} to={item.href} aria-current={active ? "page" : undefined}
        className={cn("flex h-9 items-center gap-2 px-4 text-sm", active ? activeClass : idleClass)}>
        <Icon className="size-5" aria-hidden="true" />
        <span className="leading-snug">{item.label}</span>
      </Link>
    );
  }

  function renderEntities() {
    if (collapsed)
      return (
        <HoverCard key="entities">
          <HoverCardTrigger delay={150} closeDelay={150} render={
            <Link to={href("entities")} aria-label="Open entity types menu" aria-haspopup="true"
              className={cn("flex h-9 items-center justify-center", entitiesActive ? activeClass : idleClass)} />}>
            <Database className="size-5" aria-hidden="true" />
          </HoverCardTrigger>
          <HoverCardContent side="right" align="start" className="w-52 p-2">
            <div className="mb-1 text-xs font-semibold text-muted-foreground">Entities</div>
            <TypeLinks groups={groups} activeType={activeType} compact />
          </HoverCardContent>
        </HoverCard>
      );
    return (
      <div key="entities">
        <button type="button" aria-expanded={entitiesOpen} onClick={() => setEntitiesOpen(open => !open)}
          className={cn("flex h-9 w-full items-center gap-2 px-4 text-sm",
            entitiesActive ? "bg-muted text-foreground" : idleClass)}>
          <Database className="size-5" aria-hidden="true" />
          <span className="leading-snug">Entities</span>
          {entitiesOpen ? <ChevronDown className="ml-auto size-4" aria-hidden="true" />
            : <ChevronRight className="ml-auto size-4" aria-hidden="true" />}
        </button>
        {entitiesOpen && <TypeLinks groups={groups} activeType={activeType} compact={false} />}
      </div>
    );
  }

  const [dashboard, ...rest] = mainItems;
  return (
    <nav aria-label="Main navigation" data-expanded={!collapsed}
      onMouseEnter={cancelCollapse}
      onMouseLeave={() => {
        if (pinned) return;
        cancelCollapse();
        leaveTimer.current = setTimeout(() => setExpanded(false), COLLAPSE_DELAY_MS);
      }}
      className={cn("flex h-full shrink-0 flex-col border-r border-border bg-card transition-[width] duration-150 ease-in-out",
        collapsed ? "w-12" : "w-60")}>
      {collapsed ? (
        <div className="flex flex-col items-center py-3">
          <Button variant="ghost" size="icon" aria-label="Expand sidebar" aria-expanded={false}
            onClick={() => setExpanded(true)}>
            <Menu className="size-5" aria-hidden="true" />
          </Button>
        </div>
      ) : (
        <div className="flex items-center justify-end gap-1 px-2 py-3">
          <Button variant="ghost" size="icon" aria-label="Collapse sidebar" aria-expanded={true}
            onClick={() => {
              if (pinned) {
                setPinned(false);
                writeSidebarPinned(false);
              }
              setExpanded(false);
            }}>
            <Menu className="size-5" aria-hidden="true" />
          </Button>
          <Button variant="ghost" size="icon" aria-pressed={pinned} aria-label={pinned ? "Unpin sidebar" : "Pin sidebar open"}
            onClick={togglePin}>
            {pinned ? <PinOff className="size-4" aria-hidden="true" /> : <Pin className="size-4" aria-hidden="true" />}
          </Button>
        </div>
      )}
      <div className="min-h-0 flex-1 overflow-x-hidden overflow-y-auto">
        {hasTeam && (
          <div className="flex flex-col gap-1">
            {dashboard && renderItem(dashboard)}
            {renderEntities()}
            {rest.map(renderItem)}
          </div>
        )}
        {admin.length > 0 && (
          <>
            {hasTeam && <Separator className="my-2" />}
            {!collapsed && (
              <div className="px-4 pt-1 pb-1 text-[11px] font-semibold tracking-widest text-muted-foreground uppercase">
                Admin
              </div>
            )}
            <div className="flex flex-col gap-1">{admin.map(renderItem)}</div>
          </>
        )}
      </div>
    </nav>
  );
}
