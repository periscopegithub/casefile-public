import {describe, expect, it} from "vitest";
import {dateText, downloadName, KIND_LABELS, SEED_EXPORT_SENTENCE, SEED_EXPORT_SOURCE, SOURCES_PAGE_SIZE,
  sourceDetailSchema} from "./sourcesContracts";
import {seedExportDocument, sourceDocument} from "../dashboard/screensTestSupport";

describe("the sources contracts", () => {
  it("parses the source detail with its source id and entity ids", () => {
    // Given a document as the server shows it.
    const document = sourceDetailSchema.parse(sourceDocument);
    // Then its source id and the readable entities are kept.
    expect(document).toEqual(sourceDocument);
    expect([document.data_source_id, document.entity_ids]).toEqual(["seed-cnb-surveillance", ["p01", "ph1"]]);
    expect(sourceDetailSchema.parse(seedExportDocument).data_source_id).toBe(SEED_EXPORT_SOURCE);
    // And a document without them gets defaults.
    const {entity_ids: _ids, data_source_id: _source, sha256: _sha, file_sha256: _file, ...bare} =
      sourceDocument as Record<string, unknown>;
    const parsed = sourceDetailSchema.parse(bare);
    expect([parsed.entity_ids, parsed.data_source_id, parsed.sha256, parsed.file_sha256]).toEqual([[], "", "", ""]);
    // And an unknown kind is refused.
    expect(sourceDetailSchema.safeParse({...(sourceDocument as object), kind: "image"}).success).toBe(false);
    expect(SOURCES_PAGE_SIZE).toBe(25);
    expect(SEED_EXPORT_SENTENCE).toBe("The whole export: readable only with every seed source.");
  });

  it("formats dates, kinds and download names", () => {
    // Given dates as the server sends them.
    // Then an ISO date shows as its day, and anything else as given.
    expect(dateText("2026-10-03T08:00:00.000Z")).toBe("2026-10-03");
    expect(dateText("")).toBe("");
    expect(dateText("March")).toBe("March");
    // And kinds have their labels.
    expect(KIND_LABELS).toEqual({text: "Text", csv: "CSV", pdf: "PDF"});
    // And a download without a server name is named by id and kind.
    const document = sourceDetailSchema.parse(sourceDocument);
    expect(downloadName(document)).toBe("JD-TEXT-t1.txt");
    expect(downloadName({...document, kind: "csv"})).toBe("JD-TEXT-t1.csv");
    expect(downloadName({...document, kind: "pdf"})).toBe("JD-TEXT-t1.pdf");
  });
});
