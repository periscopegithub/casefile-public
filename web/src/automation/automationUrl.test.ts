import {describe, expect, it} from "vitest";
import {normalizeView} from "../copilot/viewContextContract";
import {AUTOMATION_URL_OPTIONS, automationHref, automationParsers} from "./automationUrl";
import {automationView} from "./automationView";

const rest = {type_id: null, query: "", sort: null, order: null, page: 1, object_ids: [], selection_ids: [], graph: null};

describe("the automation URL", () => {
  it("builds trigger deep links and the automation view", () => {
    // Given no trigger, a trigger id and an id that needs encoding.
    // Then the link names the trigger only when one is given.
    expect(automationHref()).toBe("/automation");
    expect(automationHref("")).toBe("/automation");
    expect(automationHref("watch_new_people")).toBe("/automation?trigger=watch_new_people");
    expect(automationHref("a/b")).toBe("/automation?trigger=a%2Fb");
    // And the URL state reads the trigger, defaulting to none, and pushes a history entry.
    expect(automationParsers.trigger.defaultValue).toBe("");
    expect(AUTOMATION_URL_OPTIONS).toEqual({shallow: false, history: "push"});
    // And the view focuses the linked trigger and sends no object ids.
    expect(automationView("")).toEqual({view: "automation", title: "Automation", object_ids: [], focus_id: null});
    expect(automationView("watch_new_people")).toEqual({view: "automation", title: "Automation", object_ids: [],
      focus_id: "watch_new_people"});
    expect(normalizeView(automationView("watch_new_people"), "/automation?trigger=watch_new_people")).toEqual({
      view: "automation", title: "Automation", route: "/automation?trigger=watch_new_people", ...rest,
      focus_id: "watch_new_people"});
  });
});
