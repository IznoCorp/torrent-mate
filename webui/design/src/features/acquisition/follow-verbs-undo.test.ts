// A follow made from a list: « Annuler » only where the account may take it back, and silence inside a batch.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

const ui = vi.hoisted(() => ({
  said: [] as { message: string; undo?: () => void }[],
  rights: [] as string[],
  held: [] as Record<string, unknown>[],
  removed: 0,
}));

vi.mock("../../lib/verbs", () => ({ registerVerb: () => undefined }));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: (shown: { message: string; undo?: () => void }) => ui.said.push(shown) },
  panel: { close: () => undefined, redraw: () => undefined, produce: () => undefined },
  bridge: {}, icons: {}, dialog: undefined,
}));
vi.mock("../../lib/store-access", () => ({ store: { touch: () => undefined } }));
vi.mock("../../lib/account", async (original) => ({
  ...(await original<object>()),
  heldRights: () => ({ known: true, id: "me", forbidden: [], holds: (right: string) => ui.rights.includes(right), holdsAny: () => true }),
}));
vi.mock("./queries", () => ({
  suggestions: undefined,
  followActions: {
    all: () => ui.held,
    add: async (asked: Record<string, unknown>) => {
      ui.held.push({ ...asked, ids: asked.ids ?? { tmdb: 99 } });
      return { came: "added" };
    },
    remove: async () => { ui.removed += 1; ui.held.length = 0; return "done"; },
    restore: () => undefined,
  },
}));

const { followVerbs } = await import("./follow-verbs");
const follow = (offerUndo: boolean, quiet: boolean) =>
  followVerbs.follow("Never Followed", "movie", { tmdb: 99 }, undefined, offerUndo, quiet);

beforeEach(() => {
  Object.assign(ui, { said: [], rights: ["acquisition.follow"], held: [], removed: 0 });
});

describe("a follow from a list", () => {
  it("offers « Annuler », which takes that follow off", async () => {
    await follow(true, false);
    expect(ui.said).toHaveLength(1);
    ui.said[0].undo?.();
    await vi.waitFor(() => expect(ui.removed).toBe(1));
  });

  it("offers none to an account that may not take it back", async () => {
    ui.rights = [];
    await follow(true, false);
    expect(ui.said[0].undo).toBeUndefined();
  });

  it("says nothing inside a batch, which says its own sentence", async () => {
    expect(await follow(false, true)).toBe("added");
    expect(ui.said).toEqual([]);
  });

  it("leaves alone a medium that is not followed", async () => {
    await followVerbs.unfollow({ title: "Never Followed", kind: "movie", ids: { tmdb: 99 } });
    expect(ui.removed).toBe(0);
    expect(i18next.isInitialized).toBe(true);
  });
});
