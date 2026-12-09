import { lazy } from "react";
import type { ComponentType, LazyExoticComponent } from "react";
import type { ViewKind } from "../copilot/viewContextContract";
import { routes } from "./routes";
import type { RouteName } from "./routes";

export type Access = "team" | "admin" | "aiAdmin";
export type Screen = {
  readonly name: RouteName; readonly path: string; readonly heading: string;
  readonly view: ViewKind; readonly access: Access; readonly owner: number;
  readonly load: () => Promise<{ readonly default: ComponentType }>;
};

export const screens: readonly Screen[] = [
  { name: "dashboard", path: routes.dashboard, heading: "Dashboard", view: "dashboard", access: "team", owner: 24,
    load: () => import("../dashboard/DashboardPage").then(module => ({ default: module.DashboardPage })) },
  { name: "entities", path: routes.entities, heading: "Entities", view: "entities.list", access: "team", owner: 21,
    load: () => import("../entities/EntitiesPage").then(module => ({ default: module.EntitiesPage })) },
  { name: "compare", path: routes.compare, heading: "Compare", view: "entities.compare", access: "team", owner: 21,
    load: () => import("../entities/ComparePage").then(module => ({ default: module.ComparePage })) },
  { name: "entity", path: routes.entity, heading: "Entity 360", view: "entities.detail", access: "team", owner: 22,
    load: () => import("../entities/detail/EntityDetailPage").then(module => ({ default: module.EntityDetailPage })) },
  { name: "graph", path: routes.graph, heading: "Graph", view: "graph", access: "team", owner: 23,
    load: () => import("../graph/GraphPage").then(module => ({ default: module.GraphPage })) },
  { name: "review", path: routes.review, heading: "Review", view: "review", access: "team", owner: 24,
    load: () => import("../review/ReviewPage").then(module => ({ default: module.ReviewPage })) },
  { name: "sources", path: routes.sources, heading: "Sources", view: "sources", access: "team", owner: 24,
    load: () => import("../sources/SourcesPage").then(module => ({ default: module.SourcesPage })) },
  { name: "source", path: routes.source, heading: "Source document", view: "sources.detail", access: "team", owner: 24,
    load: () => import("../sources/SourceDetailPage").then(module => ({ default: module.SourceDetailPage })) },
  { name: "data", path: routes.data, heading: "Data", view: "data", access: "team", owner: 25,
    load: () => import("../data/DataPage").then(module => ({ default: module.DataPage })) },
  { name: "insights", path: routes.insights, heading: "Summaries & dashboards", view: "insights", access: "team", owner: 26,
    load: () => import("../insights/InsightsPage").then(module => ({ default: module.InsightsPage })) },
  { name: "hypotheses", path: routes.hypotheses, heading: "Hypotheses", view: "hypotheses", access: "team", owner: 26,
    load: () => import("../hypotheses/HypothesesPage").then(module => ({ default: module.HypothesesPage })) },
  { name: "automation", path: routes.automation, heading: "Automation", view: "automation", access: "team", owner: 26,
    load: () => import("../automation/AutomationPage").then(module => ({ default: module.AutomationPage })) },
  { name: "schema", path: routes.schema, heading: "Schema", view: "schema", access: "team", owner: 26,
    load: () => import("../schema/SchemaPage").then(module => ({ default: module.SchemaPage })) },
  { name: "orgChart", path: routes.orgChart, heading: "Org chart", view: "admin.org", access: "admin", owner: 27,
    load: () => import("../admin/OrgChart").then(module => ({ default: module.OrgChart })) },
  { name: "users", path: routes.users, heading: "Users", view: "admin.users", access: "admin", owner: 27,
    load: () => import("../admin/UsersAdmin").then(module => ({ default: module.UsersAdmin })) },
  { name: "team", path: routes.team, heading: "Team setup", view: "admin.team", access: "admin", owner: 27,
    load: () => import("../admin/TeamSetup").then(module => ({ default: module.TeamSetup })) },
  { name: "organisationAI", path: routes.organisationAI, heading: "Organisation AI", view: "settings.ai",
    access: "aiAdmin", owner: 26,
    load: () => import("../settings/OrganisationAIPage").then(module => ({ default: module.OrganisationAIPage })) },
];

export const screenComponents: Readonly<Record<RouteName, LazyExoticComponent<ComponentType>>> =
  Object.fromEntries(screens.map(screen => [screen.name, lazy(screen.load)])) as Record<
    RouteName, LazyExoticComponent<ComponentType>>;
