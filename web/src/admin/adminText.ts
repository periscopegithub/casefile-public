export const STAFF_ID_FORMAT = "Staff ids use letters, digits, dot, underscore or hyphen (up to 40).";
export const DISPLAY_NAME_LENGTH = "Display names must be 1 to 120 characters.";
export const FIELD_LENGTH: Readonly<Record<"department" | "market" | "region", string>> = {
  department: "Department must be 1 to 80 characters.",
  market: "Market must be 1 to 80 characters.",
  region: "Region must be 1 to 80 characters.",
};
export const ACCESS_CHANGED = "Someone changed this Team's access; reload.";
export const TEAM_CHANGED = "Someone changed this Team; reload.";
export const REMOVED_TEAM_LOCKED = "A removed Team can't be changed.";
export const ADD_UNDER_REMOVED = "A Team can't be added under a removed Team.";
export const NO_PARENT = "This Team has no parent.";
export const NO_TEAMS_BELOW = "This Team has no Teams below it.";
export const OWN_TEAM_ROW = "Own team — always readable";
export const SEED_NOTE = "Reads nothing unless this Team reads every seed source.";
export const ONTOGRAPH_SEED_ID = "seed-ontograph-seed";
export const NO_CHANGES = "No changes — the selection already matches.";
export const NOTHING_BESIDES_OWN = "Nothing besides the own Team.";
export const ACCESS_UPDATED = "Access updated";
export const FUNCTION_SAVED = "Function saved";
export const NO_EXTERNAL_SOURCES = "No external sources are registered yet.";
export const NO_OTHER_TEAMS = "No other Teams yet.";
export const NO_TEAMS_MATCH = "No Teams match this filter.";
export const NO_USERS_MATCH = "No users match.";
export const ORG_LOAD_FAILED = "Unable to load the org chart. Check your connection and reload the page.";
export const USERS_LOAD_FAILED = "Unable to load users. Check your connection and reload the page.";
export const TEAM_LOAD_FAILED = "Unable to load this Team's setup. Check your connection and reload the page.";
export const WRITE_FAILED = "The change could not be saved. Check your connection and try again.";
export const LOADING_ORG = "Loading the org chart…";
export const LOADING_USERS = "Loading users…";
export const LOADING_TEAM = "Loading this Team's setup…";
export const REPLICATE_PARENT_TEXT = "Replicate parent: the parent Team's sources replace this Team's selection.";
export const REPLICATE_CHILDREN_TEXT =
  "Replicate all children: the sources of every Team below replace this Team's selection.";

export function addedTeamToast(label: string): string {
  return `Added ${label}`;
}

export function savedTeamToast(label: string): string {
  return `Saved ${label}`;
}

export function removedTeamToast(label: string): string {
  return `Removed ${label}`;
}

export function addedUserToast(displayName: string, staffId: string): string {
  return `Added ${displayName} (${staffId})`;
}

export function savedUserToast(staffId: string): string {
  return `Saved ${staffId}`;
}

export function deactivatedToast(staffId: string): string {
  return `Deactivated ${staffId}`;
}

export function activatedToast(staffId: string): string {
  return `Activated ${staffId}`;
}

export function underParent(label: string): string {
  return `Under ${label}`;
}

export function removeTeamText(label: string): string {
  return `Remove ${label}? Its id stays a data source, and grants that name it stay.`;
}

export function memberCount(n: number): string {
  return n === 1 ? "1 active member" : `${n} active members`;
}

export function teamIdLine(teamId: string): string {
  return `Team id ${teamId}`;
}

export function collapseLabel(label: string): string {
  return `Collapse ${label}`;
}

export function expandLabel(label: string): string {
  return `Expand ${label}`;
}

export function teamSetupTitle(label: string | null): string {
  return label === null ? "Team setup" : `Team setup · ${label}`;
}
