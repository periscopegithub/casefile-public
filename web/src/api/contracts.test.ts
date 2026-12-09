import {describe, expect, it} from "vitest";
import {configSchema, entitySearchSchema, presentationSchema, sessionSchema} from "./contracts";

const ana = {user: {staff_id: "ana", display_name: "Ana", is_admin: false},
  team: {id: "T0003", label: "Intel unit Singapore APAC (T0003)", function: "read"}, ai_admin: false};
const zoe = {user: {staff_id: "zoe", display_name: "Zoe", is_admin: true}, team: null, ai_admin: false};
const localDeveloper = {user: {staff_id: "local-developer", display_name: "Local Developer", is_admin: true},
  team: {id: "T0001", label: "Head office Global Global (T0001)", function: "global_approver"}, ai_admin: true};
const type = (plural: string, category = "object") => ({label: plural, plural, category, color: "#3b82f6", icon: "User",
  columns: [{property: "name", label: "Name", sortable: true}], search_fields: ["name"], display_field: "name"});
const hit = (index: number) => ({id: `p${index}`, type_id: "person", name: `Person ${index}`});

describe("the shell's API contracts", () => {
  it("parses the Task 12 session payloads for ana, zoe and local-developer", () => {
    // Given the three GET /api/session payloads of Task 12 section 6.
    // Then each parses to itself.
    for (const payload of [ana, zoe, localDeveloper]) expect(sessionSchema.parse(payload)).toEqual(payload);
  });

  it("requires the team key and ai_admin", () => {
    // Given payloads missing a required key or carrying an unknown Team function.
    const {team: _team, ...withoutTeam} = ana;
    const {ai_admin: _admin, ...withoutAdmin} = ana;
    // Then none of them parse.
    expect(sessionSchema.safeParse(withoutTeam).success).toBe(false);
    expect(sessionSchema.safeParse(withoutAdmin).success).toBe(false);
    expect(sessionSchema.safeParse({...ana, team: {...ana.team, function: "write"}}).success).toBe(false);
    expect(sessionSchema.safeParse({...ana, user: {staff_id: "ana", display_name: "Ana"}}).success).toBe(false);
    expect(sessionSchema.safeParse({user_id: "ana", memberships: []}).success).toBe(false);
  });

  it("keeps presentation key order", () => {
    // Given types out of alphabetical and category order, then a type added later.
    const payload = {object_types: {text: type("Texts", "document"), person: type("People"),
      case_record: type("Cases", "event"), address: type("Addresses"), vessel: type("Vessels")},
      link_types: {owns: {label: "OWNS"}, belongs_to: {label: "BELONGS_TO"}}};
    // When the presentation is parsed.
    const parsed = presentationSchema.parse(payload);
    // Then the response order is kept.
    expect(Object.keys(parsed.object_types)).toEqual(["text", "person", "case_record", "address", "vessel"]);
    expect(Object.keys(parsed.link_types)).toEqual(["owns", "belongs_to"]);
    // And colours and categories are checked.
    expect(presentationSchema.safeParse({...payload, object_types: {person: {...type("People"), color: "#3B82F6"}}}).success)
      .toBe(false);
    expect(presentationSchema.safeParse({...payload, object_types: {person: type("People", "place")}}).success).toBe(false);
  });

  it("caps entity search at 40", () => {
    // Given search pages of 40 and 41 hits.
    const forty = {items: Array.from({length: 40}, (_, index) => hit(index))};
    // Then 40 parse and 41 are rejected, and the query is never part of the page.
    expect(entitySearchSchema.parse(forty)).toEqual(forty);
    expect(entitySearchSchema.safeParse({items: [...forty.items, hit(40)]}).success).toBe(false);
    expect(entitySearchSchema.parse({items: []})).toEqual({items: []});
    expect(entitySearchSchema.safeParse({items: [{id: "p", name: "P"}]}).success).toBe(false);
  });

  it("defaults config fields including qa", () => {
    // Given the oldest public config shape.
    const parsed = configSchema.parse({auth_mode: "development", supabase_url: "", supabase_publishable_key: "",
      ai_available: false});
    // Then the newer fields take their defaults.
    expect(parsed).toEqual({auth_mode: "development", supabase_url: "", supabase_publishable_key: "", ai_available: false,
      deployment_profile: "local", connection_console_url: null, release_id: null, qa: false});
    // And unknown modes and profiles are rejected.
    expect(configSchema.safeParse({...parsed, deployment_profile: "staging"}).success).toBe(false);
    expect(configSchema.safeParse({...parsed, auth_mode: "oauth"}).success).toBe(false);
    expect(configSchema.parse({...parsed, qa: true}).qa).toBe(true);
  });
});
