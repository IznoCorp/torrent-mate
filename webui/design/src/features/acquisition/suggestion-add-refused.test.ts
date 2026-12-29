// A suggestion whose « Ajouter » the server refused is offered again, without a reload.
//
// WHAT MAKES THIS NON-VACUOUS. The card leaves at the tap; the refusal was said and the card stayed away, spent, until
// the page was loaded again. The real `spend` and the real verb run: what is read is what the feed holds as spent.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

const state = vi.hoisted(() => ({ sugGone: new Set<number>() }));
const said: string[] = [];
let answer = "refused";
let failure: unknown;
let drawn = 0;

vi.stubGlobal("document", { querySelector: () => null });
const verbs = new Map<string, (value: string, element: HTMLElement) => Promise<unknown>>();
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (value: string, element: HTMLElement) => Promise<unknown>) => void verbs.set(name, run),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => void said.push(message) },
  panel: { close: () => undefined, redraw: () => undefined, produce: () => undefined },
  bridge: {},
  icons: {},
}));
vi.mock("../../lib/store-access", () => ({ store: { read: () => ({ state }), touch: () => undefined } }));
vi.mock("./queries", () => ({
  suggestions: () => [{ id: "movie:tmdb:7", title: "Se7en", kind: "movie", ids: { tmdb: 7 } }],
  suggestionsQuery: { queryKey: ["/api/v1/acquisition/suggestions"] },
  followActions: { all: () => [], add: async () => ({ came: answer, failure }) },
}));

const { onReserveReplaced } = await import("./reserve-positions");
onReserveReplaced(() => void (drawn += 1));
await import("./follow-verbs");

/** Taps « Ajouter » on the suggestion's card. */
const tap = () => verbs.get("follow")!("Se7en", {
  closest: () => null, dataset: { sugid: "movie:tmdb:7", fkind: "movie" },
} as unknown as HTMLElement);

describe("« Ajouter » on a suggestion", () => {
  beforeEach(() => {
    state.sugGone = new Set();
    said.length = 0;
    drawn = 0;
  });

  it("takes the card away at the tap, and brings it back when the server refuses", async () => {
    answer = "refused";
    const asked = tap();
    expect([...state.sugGone]).toEqual([0]);
    const before = drawn;
    await asked;
    expect([...state.sugGone]).toEqual([]);
    expect(drawn).toBeGreaterThan(before);
    expect(said).toEqual([i18next.t("verbs.follows.refused", { title: "Se7en" })]);
  });

  it("keeps it away once the server has accepted", async () => {
    answer = "added";
    await tap();
    expect([...state.sugGone]).toEqual([0]);
  });

  it("says that an ended show held whole has nothing to follow, rather than that the request was refused", async () => {
    answer = "refused";
    failure = { status: 409, title: "Conflict", detail: "x", code: "follow.complete", params: { followedId: "tvdb:1" } };
    await tap();
    failure = undefined;
    expect(said).toEqual([i18next.t("refusals.follow.complete")]);
  });
});
