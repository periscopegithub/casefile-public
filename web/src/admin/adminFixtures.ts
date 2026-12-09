// Contract D-30: plain JSON as the admin API sends it; this file imports no web/src/admin production module.
export type Json = Record<string, unknown>;
export type Item = {readonly id: string; readonly label: string};

const item = (id: string, label: string): Item => ({id, label});

// Task 16 §7: the 15 seed sources in D7 order.
export const SEEDS: readonly Item[] = [
  item("seed-cnb-informant", "CNB Informant"),
  item("seed-cnb-surveillance", "CNB Surveillance"),
  item("seed-text-cnb-informant", "cnb-informant"),
  item("seed-text-cnb-intercept", "cnb-intercept"),
  item("seed-text-forensic-report", "forensic-report"),
  item("seed-ica", "ICA"),
  item("seed-text-ica-intelligence", "ica-intelligence"),
  item("seed-interpol-red-notice", "Interpol Red Notice"),
  item("seed-text-interpol-alert", "interpol-alert"),
  item("seed-mas-tip-off", "MAS Tip-off"),
  item("seed-text-mas-str", "mas-str"),
  item("seed-ontograph-seed", "Ontograph seed"),
  item("seed-osint", "OSINT"),
  item("seed-spf", "SPF"),
  item("seed-text-spf-surveillance", "spf-surveillance"),
];

export const LABELS = {
  T0001: "Head office Global Global (T0001)",
  T0002: "Narcotics Singapore APAC (T0002)",
  T0003: "Intel unit Singapore APAC (T0003)",
  T0004: "Financial crime Singapore APAC (T0004)",
  T0005: "Compliance Global Global (T0005)",
  T0006: "Audit Hong Kong APAC (T0006)",
  T0007: "Cyber Hong Kong APAC (T0007)",
  T0008: "Legacy Singapore APAC (T0008) (removed)",
} as const;

const ACTIVE_USERS = "A Team with active users can't be removed.";
const ACTIVE_CHILDREN = "A Team with active child Teams can't be removed.";

type TeamFields = {readonly id: string; readonly parent: string | null; readonly department: string;
  readonly market: string; readonly region: string; readonly fn: string; readonly members: number;
  readonly refusal: string | null; readonly removed?: boolean};

function teamView(fields: TeamFields): Json {
  const label = `${fields.department} ${fields.market} ${fields.region} (${fields.id})`;
  return {id: fields.id, parent_id: fields.parent, label: fields.removed ? `${label} (removed)` : label,
    department: fields.department, market: fields.market, region: fields.region, function: fields.fn,
    active_members: fields.members, version: 1, removed: fields.removed ?? false, remove_refusal: fields.refusal};
}

const t0001 = teamView({id: "T0001", parent: null, department: "Head office", market: "Global", region: "Global",
  fn: "read_approve", members: 2, refusal: "The root Team can't be removed."});
const t0002 = teamView({id: "T0002", parent: "T0001", department: "Narcotics", market: "Singapore", region: "APAC",
  fn: "read_approve", members: 1, refusal: ACTIVE_CHILDREN});
const t0003 = teamView({id: "T0003", parent: "T0002", department: "Intel unit", market: "Singapore", region: "APAC",
  fn: "read", members: 1, refusal: ACTIVE_USERS});
const t0004 = teamView({id: "T0004", parent: "T0001", department: "Financial crime", market: "Singapore",
  region: "APAC", fn: "read", members: 1, refusal: ACTIVE_USERS});
const t0005 = teamView({id: "T0005", parent: "T0001", department: "Compliance", market: "Global", region: "Global",
  fn: "global_approver", members: 1, refusal: ACTIVE_CHILDREN});
const t0006 = teamView({id: "T0006", parent: "T0005", department: "Audit", market: "Hong Kong", region: "APAC",
  fn: "global_approver", members: 1, refusal: ACTIVE_USERS});
const t0007 = teamView({id: "T0007", parent: "T0002", department: "Cyber", market: "Hong Kong", region: "APAC",
  fn: "read", members: 0, refusal: null});
const t0008 = teamView({id: "T0008", parent: "T0004", department: "Legacy", market: "Singapore", region: "APAC",
  fn: "read", members: 0, refusal: "That Team is already removed.", removed: true});

const node = (team: Json, children: readonly Json[] = []): Json => ({...team, children: [...children]});

// The D16 tree as GET /api/admin/org sends it: siblings in D6 order.
export const d16Chart: Json = {root: node(t0001, [
  node(t0004),
  node(t0002, [node(t0003)]),
  node(t0005, [node(t0006)]),
])};

export const extendedChart: Json = {root: node(t0001, [
  node(t0004, [node(t0008)]),
  node(t0002, [node(t0007), node(t0003)]),
  node(t0005, [node(t0006)]),
])};

const userTeam = (id: keyof typeof LABELS) => ({id, label: LABELS[id], removed: false});

function user(staffId: string, displayName: string, team: keyof typeof LABELS | null,
  flags: {readonly admin?: boolean; readonly active?: boolean; readonly email?: boolean} = {}): Json {
  return {staff_id: staffId, display_name: displayName,
    sign_in_email: flags.email ? `${staffId}@ontograph.invalid` : null, team: team ? userTeam(team) : null,
    is_admin: flags.admin ?? false, active: flags.active ?? true, version: 1};
}

export const d16Users: readonly Json[] = [
  user("ana", "Ana", "T0003", {email: true}),
  user("ben", "Ben", "T0002"),
  user("cara", "Cara", "T0001"),
  user("gil", "Gil", "T0005"),
  user("hal", "Hal", "T0006"),
  user("ida", "Ida", "T0003", {active: false}),
  user("local-developer", "Local Developer", "T0001", {admin: true, email: true}),
  user("vic", "Vic", "T0004"),
  user("zoe", "Zoe", null, {admin: true}),
];

const teamItem = (id: keyof typeof LABELS): Item => item(id, LABELS[id]);

function accessView(team: Json, teams: readonly Item[], ticked: ReadonlySet<string> | "all", version: number): Json {
  const tick = (source: Item) => ({...source, checked: ticked === "all" || ticked.has(source.id)});
  return {team, own_source: {id: team.id, label: team.label}, sections: [
    {title: "External sources", items: SEEDS.map(tick)},
    {title: "Teams", items: teams.map(tick)},
  ], access_version: version};
}

export const accessT0003: Json = accessView(t0003,
  [teamItem("T0006"), teamItem("T0004"), teamItem("T0002"), teamItem("T0005"), teamItem("T0001")],
  new Set(["seed-cnb-surveillance", "seed-spf"]), 3);

export const accessT0002: Json = accessView(t0002,
  [teamItem("T0006"), teamItem("T0004"), teamItem("T0003"), teamItem("T0005"), teamItem("T0001")],
  new Set([...SEEDS.map(source => source.id), "T0003"]), 2);

export const accessT0001: Json = accessView(t0001,
  [teamItem("T0006"), teamItem("T0004"), teamItem("T0003"), teamItem("T0002"), teamItem("T0005")], "all", 2);

export const accessT0003Removed: Json = {...accessT0003,
  team: {...t0003, removed: true, label: `${LABELS.T0003} (removed)`}};

export const accessT0007: Json = accessView(t0007,
  [teamItem("T0006"), teamItem("T0004"), teamItem("T0003"), teamItem("T0008"), teamItem("T0002"), teamItem("T0005"),
    teamItem("T0001")], new Set(), 1);

export const accessT0002Bare: Json = accessView(t0002,
  [teamItem("T0006"), teamItem("T0004"), teamItem("T0003"), teamItem("T0005"), teamItem("T0001")], new Set(), 2);

const seed = (id: string): Item => {
  const found = SEEDS.find(source => source.id === id);
  if (!found) throw new Error(`Unknown seed ${id}`);
  return found;
};
const CNB_SURVEILLANCE = seed("seed-cnb-surveillance");
const SPF = seed("seed-spf");
const MAS_TIP_OFF = seed("seed-mas-tip-off");

export const parentPreviewT0003: Json = {
  was: [CNB_SURVEILLANCE, SPF],
  now: [...SEEDS, teamItem("T0002")],
  added: [...SEEDS.filter(source => source !== CNB_SURVEILLANCE && source !== SPF), teamItem("T0002")],
  removed: [],
  access_version: 3,
};

export const mixedPreview: Json = {
  was: [MAS_TIP_OFF, SPF], now: [CNB_SURVEILLANCE, SPF], added: [CNB_SURVEILLANCE], removed: [MAS_TIP_OFF],
  access_version: 3,
};

export const noChangePreview: Json = {
  was: [CNB_SURVEILLANCE, SPF], now: [CNB_SURVEILLANCE, SPF], added: [], removed: [], access_version: 3,
};

export const childrenPreviewT0002: Json = {
  was: [], now: [CNB_SURVEILLANCE, SPF, teamItem("T0003")], added: [CNB_SURVEILLANCE, SPF, teamItem("T0003")],
  removed: [], access_version: 2,
};

export const ROOT_WARNING = "No Team above this one can approve its changes; only global approvers can.";
export const defaultWarnings: Readonly<Record<string, readonly string[]>> = {T0001: [ROOT_WARNING]};

export const defaultAccesses: Readonly<Record<string, Json>> = {
  T0001: accessT0001, T0002: accessT0002, T0003: accessT0003, T0007: accessT0007,
};

export const defaultPreviews: Readonly<Record<string, Json>> = {
  "T0003:parent": parentPreviewT0003, "T0002:children": childrenPreviewT0002,
};
