import {describe, expect, it} from "vitest";
import {checkedIds, isNoChange, orderedIds, previewSummary, sameSelection} from "./accessSelection";
import {replicatePreviewSchema, teamAccessViewSchema} from "./adminContracts";
import {accessT0003, mixedPreview, noChangePreview, parentPreviewT0003} from "./adminFixtures";

const view = () => teamAccessViewSchema.parse(accessT0003);
const preview = (raw: unknown) => replicatePreviewSchema.parse(raw);

describe("the access selection", () => {
  it("starts from the ticked items", () => {
    // Given T0003's access view.
    // Then the selection is its two ticked seeds and never the own Team.
    expect([...checkedIds(view())].sort()).toEqual(["seed-cnb-surveillance", "seed-spf"]);
    expect(checkedIds(view()).has("T0003")).toBe(false);
  });

  it("becomes dirty when a tick changes and clean again when it changes back", () => {
    // Given the saved selection.
    const saved = checkedIds(view());
    // When ICA is ticked.
    const ticked = new Set([...saved, "seed-ica"]);
    // Then the selection differs.
    expect(sameSelection(saved, ticked)).toBe(false);
    // When ICA is unticked again.
    ticked.delete("seed-ica");
    // Then it matches the saved one, whatever the insertion order.
    expect(sameSelection(saved, ticked)).toBe(true);
    expect(sameSelection(new Set(["seed-spf", "seed-cnb-surveillance"]), saved)).toBe(true);
    expect(sameSelection(saved, new Set(["seed-spf"]))).toBe(false);
  });

  it("lists the selected ids in the card's order and never the own Team", () => {
    // Given a selection built out of order that also names the own Team.
    const selected = new Set(["T0001", "seed-spf", "T0003", "T0002", "seed-ica", "seed-cnb-surveillance"]);
    // Then the ids follow the card's sections and the own id is dropped.
    expect(orderedIds(view(), selected))
      .toEqual(["seed-cnb-surveillance", "seed-ica", "seed-spf", "T0002", "T0001"]);
  });

  it("summarises a preview as 'N added, M removed'", () => {
    // Given the parent preview and the mixed preview.
    // Then each summary counts the added and the removed sources.
    expect(previewSummary(preview(parentPreviewT0003))).toBe("14 added, 0 removed");
    expect(previewSummary(preview(mixedPreview))).toBe("1 added, 1 removed");
  });

  it("treats a preview with nothing added or removed as no change", () => {
    // Given a preview with nothing added or removed, and two that change something.
    // Then only the first is no change.
    expect(isNoChange(preview(noChangePreview))).toBe(true);
    expect(isNoChange(preview(mixedPreview))).toBe(false);
    expect(isNoChange(preview(parentPreviewT0003))).toBe(false);
  });
});
