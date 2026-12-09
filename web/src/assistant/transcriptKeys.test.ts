import { describe, expect, it } from "vitest";
import { transcriptTarget } from "./transcriptKeys";

type Modifiers = Partial<Record<"ctrlKey" | "altKey" | "metaKey" | "shiftKey", boolean>>;
const press = (key: string, modifiers: Modifiers = {}) => ({ key, ctrlKey: false, altKey: false, metaKey: false, shiftKey: false, ...modifiers });

describe("transcript feed keys", () => {
  it("moves to the next or previous article with Page Down and Page Up", () => {
    expect(transcriptTarget(press("PageDown"), 0, 3)).toBe(1);
    expect(transcriptTarget(press("PageDown"), 1, 3)).toBe(2);
    expect(transcriptTarget(press("PageUp"), 2, 3)).toBe(1);
    expect(transcriptTarget(press("PageUp"), 1, 3)).toBe(0);
  });
  it("stays on the first or last article instead of wrapping", () => {
    expect(transcriptTarget(press("PageUp"), 0, 3)).toBeNull();
    expect(transcriptTarget(press("PageDown"), 2, 3)).toBeNull();
    expect(transcriptTarget(press("PageDown"), 0, 1)).toBeNull();
  });
  it("leaves the feed with Control+End and Control+Home", () => {
    expect(transcriptTarget(press("End", { ctrlKey: true }), 1, 3)).toBe("after");
    expect(transcriptTarget(press("Home", { ctrlKey: true }), 1, 3)).toBe("before");
  });
  it.each([
    ["End without Control", press("End")],
    ["Home without Control", press("Home")],
    ["Shift+Page Down", press("PageDown", { shiftKey: true })],
    ["Alt+Page Up", press("PageUp", { altKey: true })],
    ["Control+Page Down", press("PageDown", { ctrlKey: true })],
    ["Meta+Page Down", press("PageDown", { metaKey: true })],
    ["Control+Shift+End", press("End", { ctrlKey: true, shiftKey: true })],
    ["Meta+Home", press("Home", { metaKey: true })],
    ["Arrow Down", press("ArrowDown")],
    ["Enter", press("Enter")],
  ])("leaves %s to the browser", (_name, key) => {
    expect(transcriptTarget(key, 1, 3)).toBeNull();
  });
  it("ignores keys when focus is not inside an article of the feed", () => {
    expect(transcriptTarget(press("PageDown"), -1, 3)).toBeNull();
    expect(transcriptTarget(press("End", { ctrlKey: true }), -1, 3)).toBeNull();
    expect(transcriptTarget(press("PageUp"), 3, 3)).toBeNull();
  });
});
