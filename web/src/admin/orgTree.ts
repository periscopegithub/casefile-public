import type { OrgTeam, TeamView } from "./adminContracts";

export type TreeRow = { readonly team: OrgTeam; readonly level: number; readonly ancestors: readonly string[] };

export function flattenTree(root: OrgTeam): TreeRow[] {
  const rows: TreeRow[] = [];
  const visit = (team: OrgTeam, ancestors: readonly string[]) => {
    rows.push({ team, level: ancestors.length + 1, ancestors });
    for (const child of team.children) visit(child, [...ancestors, team.id]);
  };
  visit(root, []);
  return rows;
}

export function findTeam(root: OrgTeam, teamId: string): OrgTeam | null {
  return flattenTree(root).find(row => row.team.id === teamId)?.team ?? null;
}

function compareKey(a: string | number, b: string | number): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

// The D6 key, compared code unit by code unit as Python compares strings (never localeCompare).
export function compareTeams(a: TeamView, b: TeamView): number {
  const key = (team: TeamView) => [team.region.toLowerCase(), team.market.toLowerCase(),
    team.department.toLowerCase(), team.id.length, team.id] as const;
  const left = key(a);
  const right = key(b);
  for (let index = 0; index < left.length; index += 1) {
    const order = compareKey(left[index] as string | number, right[index] as string | number);
    if (order !== 0) return order;
  }
  return 0;
}

export function sortedTeams(root: OrgTeam): TeamView[] {
  return flattenTree(root).map(row => row.team).sort(compareTeams);
}

export function joinableTeams(root: OrgTeam): TeamView[] {
  return sortedTeams(root).filter(team => !team.removed);
}

export function descendantIds(root: OrgTeam, teamId: string): ReadonlySet<string> {
  const team = findTeam(root, teamId);
  if (team === null) return new Set();
  return new Set(flattenTree(team).slice(1).map(row => row.team.id));
}

export function moveTargets(root: OrgTeam, teamId: string): TeamView[] {
  const below = descendantIds(root, teamId);
  return joinableTeams(root).filter(team => team.id !== teamId && !below.has(team.id));
}

export function hasActiveDescendants(root: OrgTeam, teamId: string): boolean {
  const team = findTeam(root, teamId);
  return team !== null && flattenTree(team).slice(1).some(row => !row.team.removed);
}

export function visibleRows(rows: readonly TreeRow[], collapsed: ReadonlySet<string>, filter: string): TreeRow[] {
  const needle = filter.trim().toLowerCase();
  if (needle === "") return rows.filter(row => !row.ancestors.some(id => collapsed.has(id)));
  const shown = new Set<string>();
  for (const row of rows) {
    if (!row.team.label.toLowerCase().includes(needle)) continue;
    shown.add(row.team.id);
    for (const id of row.ancestors) shown.add(id);
  }
  return rows.filter(row => shown.has(row.team.id));
}
