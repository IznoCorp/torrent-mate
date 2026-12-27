// An identifier names media, and follows none by itself: the person chooses the one they see.
//
// WHAT MAKES THIS NON-VACUOUS. TMDB 603 is a film and a series; the series came first and was followed at the tap.
// The real `askById` and the real `add` verb run here, over a layer that answers both: what is read is what each left
// asks to follow, and the card each medium gets.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Follow, SearchResult } from "./types";

const followed: [string, string, unknown][] = [];
const said: string[] = [];
const verbs = new Map<string, (value: string) => unknown>();
let follows: Follow[] = [];

const SERIES = { title: "Veronica's Closet", year: 1997, kind: "show", owned: false, followed: false, ids: { tmdb: 603 } };
const FILM = { title: "Matrix", year: 1999, kind: "movie", owned: false, followed: false, ids: { tmdb: 603 } };

vi.mock("../../lib/query-client", async (original) => ({
  ...(await original<typeof import("../../lib/query-client")>()),
  read: async () => ({ results: [SERIES, FILM] }),
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (value: string) => unknown) => void verbs.set(name, run),
}));
vi.mock("../../lib/shell-doors", async (original) => ({
  ...(await original<typeof import("../../lib/shell-doors")>()),
  toast: { show: ({ message }: { message: string }) => void said.push(message) },
  panel: { close: () => undefined },
  redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  store: { read: () => ({ state: {} }), touch: () => undefined, write: () => undefined },
  useUiState: () => ({}),
}));
vi.mock("./follow-verbs", () => ({
  followVerbs: {
    follow: async (title: string, kind: string, ids: unknown) => {
      followed.push([title, kind, ids]);
      return true;
    },
  },
  sayFollowed: (title: string) => void said.push(`already:${title}`),
}));
vi.mock("./queries", () => ({ followActions: { all: () => follows } }));

const { askById } = await import("./add-verbs");
const { forgetAdded, setFoundById } = await import("./add-visit");
const { positionById } = await import("./result-at");
const { resultCard } = await import("./result-card");

describe("« ou ajouter par identifiant »", () => {
  beforeEach(async () => {
    followed.length = 0;
    said.length = 0;
    follows = [];
    forgetAdded(FILM as unknown as SearchResult);
    await i18next.changeLanguage("fr");
    setFoundById(await askById("TMDB", "603"));
  });

  it("follows nothing for having been asked, however many media the number names", () => {
    expect(followed).toEqual([]);
    expect(said).toEqual([]);
  });

  it("shows each medium by its title and its year, with its own act", () => {
    const cards = [SERIES, FILM].map((one, at) => resultCard(one as unknown as SearchResult, positionById(at), [], true));
    expect(cards[0]).toContain("1997");
    expect(cards[1]).toContain("Matrix");
    expect(cards[1]).toContain(`data-add="${positionById(1)}"`);
  });

  it("follows the one chosen, and that one alone", async () => {
    await verbs.get("add")!(positionById(1));
    expect(followed).toEqual([["Matrix", "movie", { tmdb: 603 }]]);
  });

  it("says a medium already followed, offers no act on it and asks nothing", async () => {
    follows = [{ title: "Matrix", kind: "movie", status: "pending", ids: { tmdb: 603 } } as unknown as Follow];
    const card = resultCard(FILM as unknown as SearchResult, positionById(1), follows, true);
    expect(card).toContain(i18next.t("screens.add.alreadyFollowed"));
    expect(card).not.toContain("data-add=");
    await verbs.get("add")!(positionById(1));
    expect(followed).toEqual([]);
    expect(said).toEqual(["already:Matrix"]);
  });

  it("goes on offering the series that shares the number of a film already followed", () => {
    follows = [{ title: "Matrix", kind: "movie", status: "pending", ids: { tmdb: 603 } } as unknown as Follow];
    expect(resultCard(SERIES as unknown as SearchResult, positionById(0), follows, true)).toContain("data-add=");
  });
});
