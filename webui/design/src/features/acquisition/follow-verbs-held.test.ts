// A follow's act the outbox keeps is said kept, never done ([850]).
//
// WHAT MAKES THIS NON-VACUOUS. The verbs are the registered ones, run as a tap runs them; the follows'
// actions answer « held », which is what they answer when `send` hands back the outbox's own mark. A
// pause, a removal and an addition each went on to their done sentence over a write that had not left.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

const verbs = new Map<string, (value: string, element: HTMLElement) => void>();
const said: { message: string; undo?: () => void }[] = [];
const held = [{ title: "Lucky", kind: "movie", status: "pending", ids: { tmdb: 22 } }];

vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (value: string, element: HTMLElement) => void) => void verbs.set(name, run),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: (shown: { message: string; undo?: () => void }) => said.push(shown) },
  panel: { close: () => undefined, redraw: () => undefined, produce: () => undefined },
  bridge: {},
  icons: {},
  dialog: undefined,
}));
vi.mock("../../lib/store-access", () => ({ store: { touch: () => undefined } }));
vi.mock("./queries", () => ({
  suggestions: undefined,
  followActions: {
    all: () => held,
    setStatus: async () => "held",
    remove: async () => "held",
    add: async () => ({ came: "held" }),
    restore: () => undefined,
  },
}));

const { followVerbs } = await import("./follow-verbs");

/** The element of a row or a panel act carrying a follow's key. */
const tapped = (followKey: string) => ({ closest: () => null, dataset: { followKey } }) as unknown as HTMLElement;
const KEPT = i18next.t("verbs.acquisition.held");

describe("a follow's act the outbox keeps", () => {
  beforeEach(() => {
    said.length = 0;
  });

  it.each(["pause", "remove"])("%s says it is kept, and still offers its undo", async (verb) => {
    verbs.get(verb)?.("Lucky", tapped("tmdb:22"));
    await vi.waitFor(() => expect(said).toHaveLength(1));

    expect(said[0].message).toBe(KEPT);
    expect(typeof said[0].undo).toBe("function");
  });

  it("an addition says it is kept, never « ajouté »", async () => {
    await followVerbs.follow("Never Followed", "movie", { tmdb: 99 });

    expect(said.map((one) => one.message)).toEqual([KEPT]);
  });
});
