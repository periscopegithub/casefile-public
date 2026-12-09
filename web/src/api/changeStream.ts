export type StreamEvent = { readonly event: string; readonly data: string };

export function parseEvents(chunk: string, buffer: string): { events: StreamEvent[]; buffer: string } {
  let text = buffer + chunk;
  // A lone trailing \r may be the first half of \r\n, so it waits for the next chunk.
  const held = text.endsWith("\r") ? "\r" : "";
  if (held) text = text.slice(0, -1);
  const blocks = text.replace(/\r\n?/g, "\n").split("\n\n");
  const rest = blocks.pop() ?? "";
  const events: StreamEvent[] = [];
  for (const block of blocks) {
    let event = "", data: string[] = [];
    for (const line of block.split("\n")) {
      if (!line || line.startsWith(":")) continue;
      const colon = line.indexOf(":");
      const field = colon < 0 ? line : line.slice(0, colon);
      const value = colon < 0 ? "" : line.slice(colon + 1).replace(/^ /, "");
      if (field === "event") event = value;
      else if (field === "data") data = [...data, value];
    }
    if (event || data.length) events.push({ event: event || "message", data: data.join("\n") });
  }
  return { events, buffer: rest + held };
}

export function nextDelay(attempt: number): number {
  return [1000, 2000][attempt] ?? 5000;
}
