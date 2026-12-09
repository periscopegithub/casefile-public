import {afterEach, describe, expect, it, vi} from "vitest";
import {currentGraphCommands, currentGraphSearch, registerGraphCommands, subscribeGraphCommands, waitForGraphCommands}
  from "./GraphCommands";
import type {GraphCommands} from "./GraphCommands";

const commands = (name: string): GraphCommands => ({
  expand: async () => ({ok: true, message: `${name} expand`}),
  findPath: async () => ({ok: true, message: `${name} path`}),
  filterTypes: () => ({ok: true, message: `${name} filter`}),
  select: () => ({ok: true, message: `${name} select`}),
});
const cleanups: (() => void)[] = [];
const register = (registered: GraphCommands, search: string) => {
  const off = registerGraphCommands(registered, search);
  cleanups.push(off);
  return off;
};
const tick = () => new Promise(resolve => setTimeout(resolve, 0));

afterEach(() => { for (const off of cleanups.splice(0)) off(); });

describe("the graph commands", () => {
  it("registers, replaces and unregisters the graph's commands", () => {
    // Given no open graph and a listener.
    const listener = vi.fn();
    const unsubscribe = subscribeGraphCommands(listener);
    expect(currentGraphCommands()).toBeNull();
    expect(currentGraphSearch()).toBeNull();
    // When the graph registers its commands for a seed and then again for an empty search.
    const first = commands("first"), second = commands("second");
    const offFirst = register(first, "?seed=a");
    expect([currentGraphCommands(), currentGraphSearch()]).toEqual([first, "?seed=a"]);
    const offSecond = register(second, "");
    // Then the last registration wins.
    expect(currentGraphCommands()).toBe(second);
    expect(currentGraphSearch()).toBe("");
    // When the replaced registration unregisters.
    offFirst();
    // Then the current one stays.
    expect(currentGraphCommands()).toBe(second);
    // When the current one unregisters.
    offSecond();
    // Then no commands remain and the listener heard every change.
    expect(currentGraphCommands()).toBeNull();
    expect(currentGraphSearch()).toBeNull();
    expect(listener).toHaveBeenCalledTimes(3);
    unsubscribe();
    register(first, "");
    expect(listener).toHaveBeenCalledTimes(3);
  });

  it("waits for the graph to register its commands", async () => {
    // Given a caller waiting before the graph opens.
    const waiting = waitForGraphCommands();
    const opened = commands("opened");
    // When the graph registers.
    register(opened, "?seed=a");
    // Then the wait resolves with those commands, and a later wait resolves at once.
    await expect(waiting).resolves.toBe(opened);
    await expect(waitForGraphCommands()).resolves.toBe(opened);
  });

  it("rejects when the graph does not open in time or the wait is aborted", async () => {
    // Given no open graph.
    // When a wait times out, then it rejects with the D12 sentence.
    await expect(waitForGraphCommands({timeoutMs: 50})).rejects.toThrow("The graph is not open.");
    // When a wait is aborted.
    const controller = new AbortController();
    const waiting = waitForGraphCommands({signal: controller.signal});
    controller.abort();
    // Then it rejects the same way and a later registration does not revive it.
    await expect(waiting).rejects.toThrow("The graph is not open.");
    register(commands("late"), "");
  });

  it("waits for the commands of the given location", async () => {
    // Given commands registered for the previous seed.
    const offPrevious = register(commands("previous"), "?seed=a");
    let resolved: GraphCommands | null = null;
    const waiting = waitForGraphCommands({search: "?seed=b"}).then(found => { resolved = found; return found; });
    await tick();
    // Then a wait for the new seed's location stays pending.
    expect(resolved).toBeNull();
    // When the previous registration ends while the new load runs.
    offPrevious();
    await tick();
    // Then it still waits.
    expect(resolved).toBeNull();
    // When the graph registers for the new location.
    const loaded = commands("loaded");
    register(loaded, "?seed=b");
    // Then the wait resolves with the new commands.
    await expect(waiting).resolves.toBe(loaded);
  });
});
