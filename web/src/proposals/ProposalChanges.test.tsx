import {renderToStaticMarkup} from "react-dom/server";
import {MemoryRouter} from "react-router";
import {describe, expect, it} from "vitest";
import {presentationSchema} from "../api/contracts";
import {presentation} from "../entities/entitiesTestSupport";
import {ProposalChanges} from "./ProposalChanges";
import {citationSchema, proposedChangesSchema} from "./proposalContracts";
import type {Citation, ProposedChanges} from "./proposalContracts";

const shown = presentationSchema.parse(presentation);
const changes = proposedChangesSchema.parse({
  objects: [{id: "n1", type_id: "person", name: "Lim Ah Kow"}],
  links: [{id: "L1", type_id: "uses", source_id: "n1", target_id: "ph1"}],
  retire: [{id: "l3", type_id: "owns", source_id: "p01", target_id: "o9"}],
  tasks: ["Check the Geylang lease"],
  type_change: {subject: "object:vessel", type_kind: "object", type_id: "vessel", status: "deprecated"},
});
const citation: Citation = citationSchema.parse({evidence_id: "JD-TEXT-t1", version: 1, locator: "line 1",
  quote: "seen using +65 8777 8888"});

function render(value: ProposedChanges | null, cited: Citation | null, status: "pending" | "approved" | "rejected" = "pending") {
  return renderToStaticMarkup(<MemoryRouter>
    <ProposalChanges changes={value} citation={cited} status={status} presentation={shown}
      names={{ph1: "+65 8777 8888", p01: "Tan Wei Ming"}} />
  </MemoryRouter>);
}

describe("the proposed changes", () => {
  it("lists created entities, links, retired links and tasks with their labels", () => {
    // Given a proposal that creates a person, links it to a phone, retires a link, adds a task and changes a type.
    const html = render(changes, null);
    // Then each change reads with presentation labels and names, the created entity's name first.
    expect(html).toContain("Create Person “Lim Ah Kow”");
    expect(html).toContain("Link Lim Ah Kow → +65 8777 8888 as USES");
    // And an entity without a known name falls back to its id.
    expect(html).toContain("Retire OWNS: Tan Wei Ming → o9");
    expect(html).toContain("Create task “Check the Geylang lease”");
    expect(html).toContain("Change the object type vessel");
  });

  it("shows the cited passage with a link to its source document", () => {
    // Given a proposal citing the surveillance log.
    const html = render(changes, citation);
    // Then the passage is quoted with a link to its document and its locator.
    expect(html).toMatch(/<blockquote[^>]*>seen using \+65 8777 8888<\/blockquote>/);
    expect(html).toContain('href="/sources/JD-TEXT-t1"');
    expect(html).toContain("Open source document");
    expect(html).toContain("line 1");
    // And the heading follows the proposal's status.
    expect(html).toContain("On approval");
    expect(render(changes, citation, "approved")).toContain("Applied on approval");
    expect(render(changes, citation, "rejected")).toContain("Not applied");
    expect(render(changes, citation, "approved")).not.toContain("Not applied");
    // And a citation alone is still shown.
    expect(render(proposedChangesSchema.parse({}), citation)).toContain("Open source document");
  });

  it("renders nothing for an empty change", () => {
    // Given no changes and no citation.
    // Then nothing is rendered.
    expect(render(proposedChangesSchema.parse({}), null)).toBe("");
    expect(render(null, null)).toBe("");
  });
});
