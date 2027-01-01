// The browser's own question before a reload or a closed tab, asked only while something is unsaved.
//
// WHAT MAKES THIS NON-VACUOUS. The listeners the page holds are read, and the event is fired at them: with nothing
// unsaved there is none, and it leaves with the last unsaved change.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createStore } from "./store";

let listeners: Set<(event: Event) => void>;

/** Fires a `beforeunload` at the page, and says whether the browser would ask. */
function asks(): boolean {
  const event = { preventDefault: vi.fn(), returnValue: undefined } as unknown as Event;
  for (const listener of listeners) listener(event);
  return vi.mocked(event.preventDefault).mock.calls.length > 0;
}

beforeEach(() => {
  vi.resetModules();
  listeners = new Set();
  vi.stubGlobal("addEventListener", (type: string, listener: (event: Event) => void) => {
    if (type === "beforeunload") listeners.add(listener);
  });
  vi.stubGlobal("removeEventListener", (type: string, listener: (event: Event) => void) => {
    if (type === "beforeunload") listeners.delete(listener);
  });
});
afterEach(() => vi.unstubAllGlobals());

/** Installs the guard over a store and pending edits a test moves. */
async function installed() {
  const store = createStore();
  const edits = { waiting: 0 };
  const { fillPendingEditsDoor } = await import("../lib/pending-edits-door");
  fillPendingEditsDoor({ waiting: () => edits.waiting } as never);
  const guard = await import("./unload-guard");
  guard.installUnloadGuard(store);
  return { store, edits, guard, drafts: await import("../lib/screen-draft") };
}

describe("a reload or a closed tab", () => {
  it("asks nothing while nothing is unsaved", async () => {
    await installed();
    expect(listeners.size).toBe(0);
  });

  it("asks while a setting waits to be saved, and no longer once it is", async () => {
    const { store, edits } = await installed();
    edits.waiting = 1;
    store.touch();
    expect(asks()).toBe(true);
    edits.waiting = 0;
    store.touch();
    expect(listeners.size).toBe(0);
  });

  it("asks while a screen holds changes, and no longer once they are dropped", async () => {
    const { drafts } = await installed();
    drafts.sayDrawn("/settings/ranking", { nameKey: "screens.ranking.title", waiting: 1 });
    expect(asks()).toBe(true);
    drafts.forgetDrafts();
    expect(listeners.size).toBe(0);
  });

  it("asks nothing of the fresh document another account signs in to", async () => {
    const { store, edits, guard } = await installed();
    edits.waiting = 1;
    store.touch();
    guard.releaseUnloadGuard();
    store.touch();
    expect(listeners.size).toBe(0);
  });
});
