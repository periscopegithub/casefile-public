import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DesktopGuard } from "./DesktopGuard";

const notice = "Ontograph needs a desktop browser window at least 1280 × 720 pixels. Widen this window to continue.";
afterEach(() => { vi.unstubAllGlobals(); });

function render(width: number, height: number) {
  vi.stubGlobal("window", {innerWidth: width, innerHeight: height});
  let mounted = 0;
  function Child() { mounted += 1; return <p>guard-child</p>; }
  const html = renderToStaticMarkup(<DesktopGuard><Child /></DesktopGuard>);
  return {html, mounted};
}

describe("the desktop guard", () => {
  it.each([[1279, 800], [1280, 719], [640, 480]])("shows only the notice and never mounts its children at %ix%i", (width, height) => {
    // Given a window narrower than 1280 or shorter than 720 CSS px; When the guard renders.
    const {html, mounted} = render(width, height);
    // Then the notice is all there is and the child was never called.
    expect(html).toContain(notice);
    expect(html).not.toContain("guard-child");
    expect(mounted).toBe(0);
  });

  it.each([[1280, 800], [1280, 720], [1920, 1080]])("renders only its children at %ix%i", (width, height) => {
    // Given a window of at least 1280 × 720 CSS px; When the guard renders.
    const {html, mounted} = render(width, height);
    // Then the children render without the notice.
    expect(html).toBe("<p>guard-child</p>");
    expect(mounted).toBe(1);
  });
});
