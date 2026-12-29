// An add made from a suggestion or a sheet is under way on the « + » screen too, until the server has answered it.
//
// WHAT MAKES THIS NON-VACUOUS. The follows held list the add from the tap, as the real ones do: with only the « + »
// screen's own adds tracked, its card said « already followed » over an add the server could still refuse.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { Follow, SearchResult } from "./types";

const said: string[] = [];
let follows: Follow[] = [];
let sends = 0;
let answer: (outcome: string) => void = () => undefined;
let sent: () => void = () => undefined;

const verbs = new Map<string, (value: string, element: HTMLElement) => unknown>();
vi.stubGlobal("document", { querySelector: () => null });
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (value: string, element: HTMLElement) => unknown) => void verbs.set(name, run),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => void said.push(message) },
  panel: { close: () => undefined, redraw: () => undefined, produce: () => undefined },
  bridge: {},
  icons: {},
}));
vi.mock("../../lib/store-access", () => ({
  store: { read: () => ({ state: { sugGone: new Set() } }), touch: () => undefined, write: () => undefined },
}));
vi.mock("../../lib/query-client", async (original) => ({
  ...(await original<object>()), onceHeldSent: (listener: () => void) => void (sent = listener),
}));
vi.mock("./queries", () => ({
  suggestions: () => [{ id: "movie:tmdb:7", title: "Se7en", kind: "movie", ids: { tmdb: 7 } }],
  suggestionsQuery: { queryKey: ["/api/v1/acquisition/suggestions"] },
  followActions: {
    all: () => follows,
    unread: () => false,
    add: (follow: Follow) => {
      sends += 1;
      follows = [follow, ...follows];
      return new Promise((resolve) => { answer = (came) => resolve({ came }); });
    },
  },
}));

await import("./follow-verbs");
const { beginVisit, setVisitMode } = await import("./add-visit");
const { resultCard } = await import("./result-card");

const found = {
  title: "Seven", year: 1995, kind: "movie", overview: "", owned: false, followed: false,
  ids: { tmdb: 7, imdb: "tt0114369" }, poster: null,
} as unknown as SearchResult;
const card = () => resultCard(found, "t:0", follows);
const tap = (dataset: Record<string, string>) =>
  verbs.get("follow")!("Se7en", { closest: () => null, dataset } as unknown as HTMLElement);

const UNDER_WAY = i18next.t("screens.add.verb.adding");
const FOLLOWED = i18next.t("screens.add.alreadyFollowed");

describe("an add made elsewhere, looked for on the « + » screen", () => {
  beforeEach(() => {
    follows = [];
    said.length = 0;
    sends = 0;
    beginVisit();
    setVisitMode("follow");
  });

  it.each([
    ["a suggestion", { sugid: "movie:tmdb:7" }],
    ["a sheet", { fkind: "movie", followIds: JSON.stringify({ tmdb: 7 }) }],
  ])("from %s is under way until the server answers, then followed", async (_from, dataset) => {
    const asked = tap(dataset as Record<string, string>);

    expect(card()).toContain(UNDER_WAY);
    expect(card()).not.toContain(FOLLOWED);

    answer("added");
    await asked;
    expect(card()).toContain(FOLLOWED);
  });

  it("is not sent a second time while it is out, and says so", async () => {
    const asked = tap({ sugid: "movie:tmdb:7" });
    await tap({ fkind: "movie", followIds: JSON.stringify({ tmdb: 7 }) });

    expect(sends).toBe(1);
    expect(said).toEqual([i18next.t("verbs.follows.underWay", { title: "Se7en" })]);
    answer("added");
    await asked;
  });

  it("kept by the outbox, waits to be sent, and is followed once it is", async () => {
    const asked = tap({ sugid: "movie:tmdb:7" });
    answer("held");
    await asked;
    expect(card()).toContain(i18next.t("screens.add.verb.addKept"));

    sent();
    expect(card()).toContain(FOLLOWED);
  });
});
