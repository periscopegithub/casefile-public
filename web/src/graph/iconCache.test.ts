import {describe, expect, it} from "vitest";
import {iconSvg} from "./iconCache";

describe("the icon cache", () => {
  it("renders a lucide icon as a 24 px white-stroked SVG", () => {
    // Given the Phone icon of the D14 presentation, when it is rendered.
    const svg = iconSvg("Phone");
    // Then it is Ontograph's icon shape: 24 by 24, white round strokes and no fill.
    expect(svg.startsWith("<svg")).toBe(true);
    for (const attribute of ['width="24"', 'height="24"', 'viewBox="0 0 24 24"', 'stroke="white"', 'stroke-width="2"',
      'fill="none"', 'stroke-linecap="round"']) {
      expect(svg, attribute).toContain(attribute);
    }
    expect(svg).not.toBe(iconSvg("Circle"));
  });

  it("falls back to Circle for an unknown icon", () => {
    // Given an icon name no type table knows, then it renders as Circle.
    expect(iconSvg("NoSuchIcon")).toBe(iconSvg("Circle"));
    expect(iconSvg("constructor")).toBe(iconSvg("Circle"));
  });
});
