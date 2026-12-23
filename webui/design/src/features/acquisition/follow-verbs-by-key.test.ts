// « Mettre en pause » and « Retirer » act on the follow whose key the act carried (served-state P1).
//
// WHAT MAKES THIS NON-VACUOUS. Two follows share a title; the act is run as the tap runs it, on the element of
// the SECOND, and the status is written to that follow only. An act that carried no key is refused, said, and
// writes nothing — a verb that found its follow again by the title wrote the first.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

const written: [string, string][] = [];
const removed: string[] = [];
const verbs = new Map<string, (value: string, element: HTMLElement) => void>();
const said: string[] = [];
const held = [
  { title: "Lucky", kind: "movie", status: "to_grab", ids: { tmdb: 11 } },
  { title: "Lucky", kind: "movie", status: "to_grab", ids: { tmdb: 22 } },
];

vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (value: string, element: HTMLElement) => void) => void verbs.set(name, run),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => said.push(message) },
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
    setStatus: async (key: string, status: string) => {
      written.push([key, status]);
      return "done";
    },
    remove: async (key: string) => {
      removed.push(key);
      return "done";
    },
  },
}));

await import("./follow-verbs");

/** The element of a row or a panel act carrying a follow's key. */
const tapped = (followKey: string) => ({ closest: () => null, dataset: { followKey } }) as unknown as HTMLElement;

describe("the pause and the removal of one of two follows sharing a title", () => {
  beforeEach(() => {
    written.length = 0;
    removed.length = 0;
    said.length = 0;
  });

  it("pauses the follow whose key the act carried", async () => {
    verbs.get("pause")?.("Lucky", tapped("tmdb:22"));
    await new Promise((settle) => setTimeout(settle, 20));
    expect(written).toEqual([["tmdb:22", "disabled"]]);
  });

  it("removes the follow whose key the act carried", async () => {
    verbs.get("remove")?.("Lucky", tapped("tmdb:22"));
    await new Promise((settle) => setTimeout(settle, 20));
    expect(removed).toEqual(["tmdb:22"]);
  });

  it("refuses an act that carried no key, and writes nothing", async () => {
    verbs.get("pause")?.("Lucky", tapped(""));
    verbs.get("remove")?.("Lucky", tapped(""));
    await new Promise((settle) => setTimeout(settle, 20));
    expect(written).toEqual([]);
    expect(removed).toEqual([]);
    expect(said).toEqual([
      i18next.t("verbs.follows.actRefused", { title: "Lucky" }), i18next.t("verbs.follows.actRefused", { title: "Lucky" }),
    ]);
  });
});
