import {
  ChartColumn, ClipboardCheck, FileText, LayoutDashboard, Lightbulb, Network, Shapes, Sparkles, Table2,
  Users, Workflow, Zap,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import type { Presentation, Session, TypePresentation } from "../api/contracts";
import { href } from "../router/routes";
import type { RouteName } from "../router/routes";

export type NavItem = {
  readonly name: RouteName;
  readonly label: string;
  readonly href: string;
  readonly icon: LucideIcon;
};

export const mainItems: readonly NavItem[] = [
  { name: "dashboard", label: "Dashboard", href: href("dashboard"), icon: LayoutDashboard },
  { name: "graph", label: "Graph", href: href("graph"), icon: Network },
  { name: "review", label: "Review", href: href("review"), icon: ClipboardCheck },
  { name: "sources", label: "Sources", href: href("sources"), icon: FileText },
  { name: "data", label: "Data", href: href("data"), icon: Table2 },
  { name: "insights", label: "Summaries & dashboards", href: href("insights"), icon: ChartColumn },
  { name: "hypotheses", label: "Hypotheses", href: href("hypotheses"), icon: Lightbulb },
  { name: "automation", label: "Automation", href: href("automation"), icon: Zap },
  { name: "schema", label: "Schema", href: href("schema"), icon: Shapes },
];

const orgChartItem: NavItem = { name: "orgChart", label: "Org chart", href: href("orgChart"), icon: Workflow };
const usersItem: NavItem = { name: "users", label: "Users", href: href("users"), icon: Users };
const organisationAIItem: NavItem = {
  name: "organisationAI", label: "Organisation AI", href: href("organisationAI"), icon: Sparkles,
};

export function adminItems(session: Session): NavItem[] {
  const items = session.user.is_admin ? [orgChartItem, usersItem] : [];
  return session.ai_admin ? [...items, organisationAIItem] : items;
}

export function isActive(pathname: string, target: string): boolean {
  if (target === "/") return pathname === "/";
  return pathname === target || pathname.startsWith(`${target}/`);
}

export type TypeCategory = "object" | "event" | "document";

export type TypeGroup = {
  readonly category: TypeCategory;
  readonly heading: "OBJECTS" | "EVENTS" | "DOCUMENTS";
  readonly types: readonly { readonly id: string; readonly presentation: TypePresentation }[];
};

const categories: readonly { readonly category: TypeCategory; readonly heading: TypeGroup["heading"] }[] = [
  { category: "object", heading: "OBJECTS" },
  { category: "event", heading: "EVENTS" },
  { category: "document", heading: "DOCUMENTS" },
];

export function groupTypes(presentation: Presentation | null): TypeGroup[] {
  if (!presentation) return [];
  const entries = Object.entries(presentation.object_types);
  return categories
    .map(({ category, heading }) => ({
      category,
      heading,
      types: entries.filter(([, type]) => type.category === category).map(([id, type]) => ({ id, presentation: type })),
    }))
    .filter(group => group.types.length > 0);
}

export type PageLink = { readonly label: string; readonly href: string };

const entitiesLink: PageLink = { label: "Entities", href: href("entities") };

export function pageLinks(session: Session): PageLink[] {
  const admin = adminItems(session).map(({ label, href: target }) => ({ label, href: target }));
  if (session.team === null) return admin;
  const [dashboard, ...rest] = mainItems.map(({ label, href: target }) => ({ label, href: target }));
  return [...(dashboard ? [dashboard] : []), entitiesLink, ...rest, ...admin];
}

export function filterPages(links: readonly PageLink[], query: string): PageLink[] {
  const needle = query.trim().toLowerCase();
  return needle ? links.filter(link => link.label.toLowerCase().includes(needle)) : [...links];
}
