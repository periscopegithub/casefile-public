import {renderToStaticMarkup} from "react-dom/server";
import {describe, expect, it} from "vitest";
import {LiveStatus} from "./LiveStatus";

describe("the header's live status", () => {
  it("names the delivery mode in text", () => {
    // Given a live stream, then the polling fallback.
    // When the status renders.
    const live = renderToStaticMarkup(<LiveStatus mode="live" error="" />);
    const polling = renderToStaticMarkup(<LiveStatus mode="polling" error="" />);
    // Then each names its mode as a status.
    expect(live).toContain(">Live<");
    expect(live).toContain('role="status"');
    expect(polling).toContain(">Updating every 5 s<");
    expect(polling).toContain('role="status"');
  });

  it("shows nothing while paused unless live updates stopped with an error", () => {
    // Given paused live updates, with and without an error.
    // When the status renders.
    // Then it is empty without an error and names the error otherwise.
    expect(renderToStaticMarkup(<LiveStatus mode="paused" error="" />)).toBe("");
    const stopped = renderToStaticMarkup(<LiveStatus mode="paused" error="Sign in again" />);
    expect(stopped).toContain("Live updates stopped: Sign in again");
    expect(stopped).toContain('role="status"');
  });
});
