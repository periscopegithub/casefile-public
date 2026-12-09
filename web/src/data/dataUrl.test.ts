import {describe, expect, it} from "vitest";
import {routeTabs} from "../router/routes";
import {DATA_URL_OPTIONS, dataFocus, dataHref, dataParsers} from "./dataUrl";

const url = {tab: "datasets", dataset: "d1", revision: "r1", pipeline: "p1"} as const;

describe("the data URL", () => {
  it("builds data links with only the keys given", () => {
    // Given no keys, some keys, every key and an empty key.
    // Then the link names the given non-empty keys in the order tab, dataset, revision, pipeline, encoded.
    expect(dataHref()).toBe("/data");
    expect(dataHref({tab: "datasets", dataset: "d 1"})).toBe("/data?tab=datasets&dataset=d+1");
    expect(dataHref({pipeline: "p1", revision: "r1", dataset: "d1", tab: "pipelines"}))
      .toBe("/data?tab=pipelines&dataset=d1&revision=r1&pipeline=p1");
    expect(dataHref({tab: "quality", dataset: "", pipeline: ""})).toBe("/data?tab=quality");
    expect(dataHref({dataset: "d/2"})).toBe("/data?dataset=d%2F2");
    // And the URL state reads the four tabs, defaulting to Datasets, and pushes a history entry.
    expect(routeTabs.data).toEqual(["datasets", "pipelines", "quality", "imports"]);
    expect(dataParsers.tab.parse("zzz")).toBeNull();
    expect(dataParsers.tab.defaultValue).toBe("datasets");
    expect([dataParsers.dataset.defaultValue, dataParsers.revision.defaultValue, dataParsers.pipeline.defaultValue]).toEqual(["", "", ""]);
    expect(DATA_URL_OPTIONS).toEqual({shallow: false, history: "push"});
  });

  it("picks the focus of each tab", () => {
    // Given a URL with a dataset, a revision and a pipeline.
    // Then Datasets focuses the revision or else the dataset, Pipelines the pipeline, Quality the dataset and Imports nothing.
    expect(dataFocus(url)).toBe("r1");
    expect(dataFocus({...url, revision: ""})).toBe("d1");
    expect(dataFocus({...url, revision: "", dataset: ""})).toBeNull();
    expect(dataFocus({...url, tab: "pipelines"})).toBe("p1");
    expect(dataFocus({...url, tab: "pipelines", pipeline: ""})).toBeNull();
    expect(dataFocus({...url, tab: "quality"})).toBe("d1");
    expect(dataFocus({...url, tab: "quality", dataset: ""})).toBeNull();
    expect(dataFocus({...url, tab: "imports"})).toBeNull();
  });
});
