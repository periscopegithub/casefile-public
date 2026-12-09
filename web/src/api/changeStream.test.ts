import { describe, expect, it } from "vitest";
import { nextDelay, parseEvents } from "./changeStream";
import type { StreamEvent } from "./changeStream";

function feed(chunks: readonly string[]) {
  let buffer = "";
  const events: StreamEvent[] = [];
  for (const chunk of chunks) {
    const parsed = parseEvents(chunk, buffer);
    events.push(...parsed.events);
    buffer = parsed.buffer;
  }
  return { events, buffer };
}

describe("parseEvents", () => {
  const text = 'event: change\ndata: {"actor":"a"}\n\nevent: cursor\ndata: {"cursor":"c1"}\n\n';
  const expected = [{ event: "change", data: '{"actor":"a"}' }, { event: "cursor", data: '{"cursor":"c1"}' }];

  it("reads several events from one chunk", () => {
    expect(feed([text])).toEqual({ events: expected, buffer: "" });
  });

  it("reads events split at every possible position", () => {
    for (let at = 1; at < text.length; at++)
      expect(feed([text.slice(0, at), text.slice(at)]).events).toEqual(expected);
    expect(feed([...text]).events).toEqual(expected);
  });

  it("keeps an incomplete event until its blank line arrives", () => {
    const first = parseEvents("event: change\ndata: {}\n", "");
    expect(first.events).toEqual([]);
    expect(parseEvents("\n", first.buffer).events).toEqual([{ event: "change", data: "{}" }]);
  });

  it("ignores heartbeat comments and empty blocks", () => {
    expect(feed([": heartbeat\n\n", "\n\n", "event: reconnect\ndata: {}\n\n", ": heartbeat\n\n"]).events)
      .toEqual([{ event: "reconnect", data: "{}" }]);
  });

  it("tolerates CRLF line endings, also when split between \\r and \\n", () => {
    const crlf = text.replaceAll("\n", "\r\n");
    expect(feed([crlf]).events).toEqual(expected);
    for (let at = 1; at < crlf.length; at++)
      expect(feed([crlf.slice(0, at), crlf.slice(at)]).events).toEqual(expected);
  });

  it("joins multiple data lines and defaults the event name", () => {
    expect(feed(["data: one\ndata:two\n\n"]).events).toEqual([{ event: "message", data: "one\ntwo" }]);
  });
});

describe("nextDelay", () => {
  it("backs off 1 s, 2 s, 5 s and then stays at 5 s", () => {
    expect([0, 1, 2, 3, 10].map(nextDelay)).toEqual([1000, 2000, 5000, 5000, 5000]);
  });
});
