// An identifier names media, and follows none by itself: the person chooses the one they see.
//
// WHAT MAKES THIS NON-VACUOUS. TMDB 603 is a film and a series; the series came first and was followed at the tap.
// The real `askById` and the real `add` verb run here, over a layer that answers both: what is read is what each left
// asks to follow, and the card each medium gets.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { escapeHtml } from "../../lib/markup-text";
import type { Follow, SearchResult } from "./types";

const followed: [string, string, unknown][] = [];
const said: string[] = [];
let answered: Promise<string> = Promise.resolve("added");
const outbox = vi.hoisted(() => ({ sent: [] as (() => void)[] }));
const verbs = new Map<string, (value: string) => unknown>();
let follows: Follow[] = [];

const SERIES = { title: "Veronica's Closet", year: 1997, kind: "show", owned: false, followed: false, ids: { tmdb: 603 } };
const FILM = { title: "Matrix", year: 1999, kind: "movie", owned: false, followed: false, ids: { tmdb: 603 } };

vi.mock("../../lib/query-client", async (original) => ({
  ...(await original<typeof import("../../lib/query-client")>()),
  read: async () => ({ results: [SERIES, FILM] }),
  onceHeldSent: (listener: () => void) => void outbox.sent.push(listener),
}));
// THE ACCOUNT MAY ASK FOR A MEDIUM: what an add is offered to.
vi.mock("../../lib/account", async (original) => ({
  ...(await original<typeof import("../../lib/account")>()),
  heldRights: () => ({ id: "ada", holds: () => true, holdsAny: () => true }),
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
// THE REAL FOLLOW VERB RUNS: it is what records an add as out, or kept.
vi.mock("./queries", () => ({
  followActions: {
    all: () => follows,
    unread: () => false,
    add: async ({ title, kind, ids }: Follow) => {
      followed.push([title, kind, ids]);
      return { came: await answered };
    },
  },
}));

await import("./add-verbs");
await import("./panel-add");
const { askById, askedIdRead, askedIdWritten, byIdKey, installByIdLookup } = await import("./by-id-search");
const { ByIdentifier } = await import("./by-identifier");
const { addedCount, beginVisit, setVisitMode } = await import("./add-visit");
const { producerFor } = await import("../../ui/panel/contract");
const { positionById } = await import("./result-at");
const { resultCard } = await import("./result-card");

const ASKED = { provider: "TMDB", id: "603" } as const;
const cache = new QueryClient();
installByIdLookup(cache);

/** The act a medium's panel offers on it, as its card once drew it: the attribute, or nothing where none is left. */
const offered = (position: string): string => (producerFor("add")?.(position, { held: () => undefined })?.blocs ?? [])
  .flatMap((bloc) => (bloc?.type === "actions" ? bloc.actions : []))
  .flatMap((act) => (act?.target?.add === undefined || act.desactive ? [] : [`data-add="${act.target.add}"`])).join("");

describe("« ou ajouter par identifiant »", () => {
  beforeEach(async () => {
    followed.length = 0;
    said.length = 0;
    follows = [];
    outbox.sent.splice(0).forEach((heard) => heard());
    beginVisit();
    answered = Promise.resolve("added");
    await i18next.changeLanguage("fr");
    // THE IDENTIFIER ASKED IS THE ADDRESS'S, its answer the cache's: the acts read both.
    vi.stubGlobal("window", { location: { search: `?by=${encodeURIComponent(askedIdWritten(ASKED))}` } });
    cache.setQueryData(byIdKey(ASKED), await askById(ASKED));
  });

  it("follows nothing for having been asked, however many media the number names", () => {
    expect(followed).toEqual([]);
    expect(said).toEqual([]);
  });

  it("shows each medium by its title and its year, with its own act in its panel", () => {
    const cards = [SERIES, FILM].map((one, at) => resultCard(one as unknown as SearchResult, positionById(at), []));
    expect(cards[0]).toContain("1997");
    expect(cards[1]).toContain("Matrix");
    expect(cards.join("")).not.toMatch(/data-add|data-part="card\/foot"/);
    expect(offered(positionById(1))).toBe(`data-add="${positionById(1)}"`);
  });

  it("follows the one chosen, and that one alone", async () => {
    await verbs.get("add")!(positionById(1));
    expect(followed).toEqual([["Matrix", "movie", { tmdb: 603 }]]);
  });

  it("says the ask is out until the server answers, and counts it only then", async () => {
    let answer: (outcome: string) => void = () => undefined;
    answered = new Promise((settle) => { answer = settle; });
    const card = () => resultCard(FILM as unknown as SearchResult, positionById(1), follows);
    const act = verbs.get("add")!(positionById(1));
    // THE FOLLOWS HELD LIST IT ALREADY, as the act writes them before the answer.
    follows = [{ title: "Matrix", kind: "movie", status: "unverified", ids: { tmdb: 603 } } as unknown as Follow];
    expect(card()).toContain(i18next.t("screens.add.verb.adding"));
    expect(card()).not.toContain(i18next.t("screens.add.verb.added"));
    expect(offered(positionById(1))).toBe("");
    expect(addedCount()).toBe(0);
    await verbs.get("add")!(positionById(1));
    expect(followed).toHaveLength(1);

    answer("added");
    await act;
    expect(card()).toContain(i18next.t("screens.add.verb.added"));
    expect(addedCount()).toBe(1);

    // GIVEN UP SINCE, here or elsewhere: the check held by the visit went on saying « added », and offered nothing.
    follows = [];
    expect(card()).not.toContain(i18next.t("screens.add.verb.added"));
    expect(offered(positionById(1))).not.toBe("");
    expect(addedCount()).toBe(0);
  });

  // PLAYED: the screen left and opened again while the request was out read « already followed », then « added ».
  it("still says the ask is out on a screen opened again before the answer, and never to a folder", async () => {
    let answer: (outcome: string) => void = () => undefined;
    answered = new Promise((settle) => { answer = settle; });
    const card = () => resultCard(FILM as unknown as SearchResult, positionById(1), follows);
    const act = verbs.get("add")!(positionById(1));
    follows = [{ title: "Matrix", kind: "movie", status: "unverified", ids: { tmdb: 603 } } as unknown as Follow];
    beginVisit();
    expect(card()).toContain(i18next.t("screens.add.verb.adding"));
    expect(card()).not.toContain(i18next.t("screens.add.alreadyFollowed"));

    // THE SAME MEDIUM OFFERED TO A FOLDER is another question, and its act stays.
    setVisitMode("identify");
    try {
      expect(offered(positionById(1))).not.toBe("");
      answer("added");
      await act;
      expect(card()).not.toContain(i18next.t("screens.add.verb.associated"));
    } finally {
      setVisitMode("follow");
    }
  });

  // PLAYED offline: the message said that the act was kept, over a card reading « already followed ».
  it("says an add the outbox keeps waits to be sent, until it is", async () => {
    answered = Promise.resolve("held");
    await verbs.get("add")!(positionById(1));
    follows = [{ title: "Matrix", kind: "movie", status: "unverified", ids: { tmdb: 603 } } as unknown as Follow];
    beginVisit();
    const card = () => resultCard(FILM as unknown as SearchResult, positionById(1), follows);
    const label = () => (producerFor("add")?.(positionById(1), { held: () => undefined })?.blocs ?? [])
      .flatMap((bloc) => (bloc && bloc.type === "actions" ? bloc.actions : []))[0]?.text;
    const followedLabel = i18next.t("screens.add.alreadyFollowed");
    // As a card writes it: the apostrophe is escaped.
    const waits = i18next.t("screens.add.verb.addKept");
    expect(label()).toBe(waits);
    expect(card()).toContain(escapeHtml(waits));
    expect(card()).not.toContain(followedLabel);
    expect(offered(positionById(1))).toBe("");

    outbox.sent.splice(0).forEach((heard) => heard());
    expect(card()).toContain(followedLabel);
    expect(label()).toBe(followedLabel);
  });

  it.each(["refused", "held"])("counts nothing the server did not take (%s)", async (outcome) => {
    answered = Promise.resolve(outcome);
    await verbs.get("add")!(positionById(1));
    expect(addedCount()).toBe(0);
    expect(offered(positionById(1))).not.toBe("");
  });

  it("says a medium already followed, offers no act on it and asks nothing", async () => {
    follows = [{ title: "Matrix", kind: "movie", status: "pending", ids: { tmdb: 603 } } as unknown as Follow];
    const card = resultCard(FILM as unknown as SearchResult, positionById(1), follows);
    expect(card).toContain(i18next.t("screens.add.alreadyFollowed"));
    expect(offered(positionById(1))).toBe("");
    await verbs.get("add")!(positionById(1));
    expect(followed).toEqual([]);
    expect(said).toEqual([i18next.t("verbs.follows.already", { title: "Matrix" })]);
  });

  it("goes on offering the series that shares the number of a film already followed", () => {
    follows = [{ title: "Matrix", kind: "movie", status: "pending", ids: { tmdb: 603 } } as unknown as Follow];
    expect(offered(positionById(0))).not.toBe("");
  });

  // PLAYED on the « + » screen: « Voir la fiche » of the series opened a film of its title the cache held, or nothing.
  it.each([[0, SERIES, "show"], [1, FILM, "movie"]] as const)(
    "opens the sheet of the very medium the number named, from its panel and from its poster (%i)",
    (at, medium, kind) => {
      const panel = producerFor("add")?.(positionById(at), { held: () => undefined });
      const targets = (panel?.blocs ?? []).flatMap((bloc) => (bloc && bloc.type === "actions" ? bloc.actions : []))
        .map((action) => action?.target);
      expect(targets.find((target) => target?.mediasheet !== undefined))
        .toEqual({ mediasheet: medium.title, provider: "tmdb", "provider-id": "603", kind });
      expect(resultCard(medium as unknown as SearchResult, positionById(at), []))
        .toMatch(new RegExp(`data-mediasheet="[^"]+" data-provider="tmdb" data-provider-id="603" data-kind="${kind}"`));
    },
  );

  // PLAYED: the sheet opened, then Retour — an empty field, no card, and a panel that could not reopen.
  it("comes back from a sheet with the field, the cards and the fold as they were left", () => {
    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client: cache },
      createElement(ByIdentifier, { identify: false, follows: [], asked: ASKED, onAsk: () => undefined })));
    expect(html).toContain(" open=\"\"");
    // NO ACT ON ITS CARDS: « add » leads their panel.
    expect(html).not.toMatch(/data-add=|data-part="card\/foot"/);
    expect(html).toMatch(/<input[^>]*value="603"/);
    expect(html).toContain("1997");
    expect(html).toContain("1999");
  });

  it("asks nothing of an address that names no identifier in its source's format", () => {
    expect(askedIdRead("tmdb:603")).toEqual(ASKED);
    expect(askedIdRead("imdb:tt0133093")).toEqual({ provider: "IMDB", id: "tt0133093" });
    for (const written of ["tmdb:tt0133093", "imdb:603", "other:603", "603", "", undefined]) expect(askedIdRead(written)).toBeNull();
  });
});
