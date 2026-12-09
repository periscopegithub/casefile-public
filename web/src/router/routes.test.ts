import { matchRoutes } from "react-router";
import { describe, expect, it } from "vitest";
import { href, routes, routeTabs } from "./routes";
import type { RouteName } from "./routes";

const table = Object.entries(routes).map(([id, path]) => ({ id, path }));
function resolve(url: string) {
  const parsed = new URL(url, "http://ontograph.invalid");
  const match = matchRoutes(table, parsed.pathname)?.[0];
  return { route: match?.route.id, params: match?.params, query: Object.fromEntries(parsed.searchParams) };
}

describe("the Ontograph routes", () => {
  it("has a constant for every D4 route and its tabs", () => {
    expect(routes).toEqual({
      dashboard: "/", entities: "/entities", entity: "/entities/:typeId/:objectId", compare: "/entities/compare",
      graph: "/graph", review: "/review", sources: "/sources", source: "/sources/:evidenceId", data: "/data",
      insights: "/insights", hypotheses: "/hypotheses", automation: "/automation", schema: "/schema",
      orgChart: "/admin/org", users: "/admin/users", team: "/admin/teams/:teamId", organisationAI: "/settings/ai",
      notFound: "*",
    });
    expect(routeTabs).toEqual({
      entity: ["overview", "timeline"], review: ["awaiting", "mine", "all", "tasks", "notes", "activity"],
      data: ["datasets", "pipelines", "quality", "imports"], insights: ["summaries", "dashboards"],
      schema: ["types", "actions"],
    });
  });

  it("encodes path params and query values, keeps list commas readable and leaves out empty values", () => {
    expect(href("dashboard")).toBe("/");
    expect(href("entities", { type: "person", q: "Tan & Wei?", sort: "name", order: "desc", page: 2 }))
      .toBe("/entities?type=person&q=Tan+%26+Wei%3F&sort=name&order=desc&page=2");
    expect(href("entities", { type: "person", q: "", page: undefined })).toBe("/entities?type=person");
    expect(href("entity", { typeId: "person", objectId: "p/1 #2" })).toBe("/entities/person/p%2F1%20%232");
    expect(href("entity", { typeId: "person", objectId: "p1" }, { tab: "timeline" })).toBe("/entities/person/p1?tab=timeline");
    expect(href("compare", { ids: ["a", "b c", "d&e"] })).toBe("/entities/compare?ids=a,b+c,d%26e");
    expect(href("graph", { seed: ["p1", "p2"], pathFrom: "p1", pathTo: "p2", view: "v#1" }))
      .toBe("/graph?seed=p1,p2&pathFrom=p1&pathTo=p2&view=v%231");
    expect(href("graph", { seed: [] })).toBe("/graph");
    expect(href("review", { tab: "awaiting" })).toBe("/review?tab=awaiting");
    expect(href("source", { evidenceId: "E 1" })).toBe("/sources/E%201");
    expect(href("team", { teamId: "north/east" })).toBe("/admin/teams/north%2Feast");
    expect(href("organisationAI")).toBe("/settings/ai");
  });

  it("resolves every link back to its own route and values through React Router", () => {
    // Given one link per route, with awkward ids and query values.
    const links: Record<RouteName, string> = {
      dashboard: href("dashboard"), entities: href("entities", { q: "Tan Wei" }),
      entity: href("entity", { typeId: "person", objectId: "p/1 #2?" }, { tab: "timeline" }),
      compare: href("compare", { ids: ["p1", "p 2"] }), graph: href("graph", { seed: ["p1"], view: "saved" }),
      review: href("review", { tab: "notes" }), sources: href("sources"), source: href("source", { evidenceId: "E 1%" }),
      data: href("data", { tab: "quality" }), insights: href("insights", { tab: "dashboards" }),
      hypotheses: href("hypotheses"), automation: href("automation"), schema: href("schema", { tab: "actions" }),
      orgChart: href("orgChart"), users: href("users"), team: href("team", { teamId: "north/east" }),
      organisationAI: href("organisationAI"),
    };
    // When React Router matches them against the route table; Then each lands on its own route with its values.
    for (const [name, link] of Object.entries(links)) expect(resolve(link).route, link).toBe(name);
    expect(resolve(links.entity)).toEqual(
      { route: "entity", params: { typeId: "person", objectId: "p/1 #2?" }, query: { tab: "timeline" } });
    expect(resolve(links.source).params).toEqual({ evidenceId: "E 1%" });
    expect(resolve(links.team).params).toEqual({ teamId: "north/east" });
    expect(resolve(links.compare).query).toEqual({ ids: "p1,p 2" });
    expect(resolve(links.entities).query).toEqual({ q: "Tan Wei" });
    expect(resolve("/entities/person").route).toBe("notFound");
    expect(resolve("/admin").route).toBe("notFound");
  });

  it("rejects missing params, unknown tabs and links to Not found at compile time", () => {
    // Never called: tsc --noEmit fails if any line below stops being a type error.
    const rejected = () => [
      // @ts-expect-error the entity route needs both ids
      href("entity", { typeId: "person" }),
      // @ts-expect-error the review tabs come from D4
      href("review", { tab: "everything" }),
      // @ts-expect-error the dashboard takes no query
      href("dashboard", { tab: "mine" }),
      // @ts-expect-error compare needs its ids
      href("compare"),
      // @ts-expect-error Not found has no link
      href("notFound"),
    ];
    expect(rejected).toBeTypeOf("function");
  });
});
