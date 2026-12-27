// A film and a show under one TMDB number are two media: a panel takes neither for the other.
//
// WHAT MAKES THIS NON-VACUOUS. TMDB numbers films and shows apart, so `tmdb:5` names one of each. The caches below
// serve the SHOW's follow and card, then the film's beside them: a lookup by `provider:id` alone attaches the show's
// to the film, in the medium's panel, in the reassignment's chooser and in a card's own panel.
import { describe, expect, it, vi } from "vitest";
import "../../lib/unit-words";
import { producerFor, type PanelCache } from "../../ui/panel/contract";
import { currentQueueQuery } from "../../lib/queue";
import type { Follow, MediumTarget } from "./follow-facts";
import { targetOfSubject } from "./medium-address";
import "./reassign";
import "./panel-follow";

type QueueCard = Parameters<MediumTarget["own"]>[0];

const seen = vi.hoisted(() => ({ target: null as unknown }));

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));
vi.mock("../../lib/store-access", () => ({ store: { read: () => ({ state: { scen: "" } }) } }));
// THE TARGET THE PRODUCER RESOLVED is what is read; the panel itself is not drawn.
vi.mock("./follow-facts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./follow-facts")>()),
  followFacts: (target: unknown) => {
    seen.target = target;
    throw new Error("resolved");
  },
}));

const ADMIN = { id: "admin", name: "Admin", kind: "admin", rights: [] };
const roster = { accounts: [{ id: "a", name: "Alpha", role: ADMIN }, { id: "b", name: "Bravo", role: ADMIN }], roles: [] };
const asker = [{ id: "a", name: "Alpha" }];

const showFollow = { title: "The show", kind: "show", ids: { tmdb: 5 }, requesters: asker } as unknown as Follow;
const filmFollow = { title: "The film", kind: "movie", ids: { tmdb: 5 }, requesters: asker } as unknown as Follow;
const showCard = { title: "The show", kind: "show", ids: { tmdb: 5 }, acquisitionId: "wanted-show", requesters: asker } as unknown as QueueCard;
const filmCard = { title: "The film", kind: "movie", ids: { tmdb: 5 }, acquisitionId: "wanted-film", requesters: [] } as unknown as QueueCard;
const unsaidCard = { title: "Unsaid", kind: null, ids: { tmdb: 5 }, acquisitionId: "wanted-unsaid", requesters: asker } as unknown as QueueCard;

/** A cache serving the roster, these follows and these cards, and the film's sheet. */
function cacheOf(follows: Follow[], cards: QueueCard[]): PanelCache {
  const queue = { takeable: cards, inFlight: [], blocked: [], arrivals: [], outages: [] };
  return {
    held: (key: readonly unknown[]) =>
      key[0] === "/api/v1/accounts" ? roster
        : key[0] === "/api/v1/acquisition/followed" ? follows
          : JSON.stringify(key) === JSON.stringify(currentQueueQuery().queryKey) ? queue
            : String(key[0]).startsWith("/api/v1/media") ? { title: "The film", ids: { tmdb: 5 } } : undefined,
  } as unknown as PanelCache;
}

/** The title of the chooser a subject opens, or null where it opens none. */
const chooser = (subject: string, cache: PanelCache) => producerFor("reassign")?.(subject, cache)?.title ?? null;

/** The target a panel kind resolves its subject to. */
function resolved(kind: string, subject: string, cache: PanelCache): MediumTarget {
  seen.target = null;
  expect(() => producerFor(kind)?.(subject, cache)).toThrow("resolved");
  return seen.target as MediumTarget;
}

describe("the panel of a film addressed by its id", () => {
  it("attaches neither the follow nor the card of the show of that number", () => {
    const target = targetOfSubject("movie:tmdb:5", [showFollow], cacheOf([showFollow], [showCard]));
    expect(target?.title).toBe("The film");
    expect(target?.follow).toBeNull();
    expect(target?.own(showCard)).toBe(false);
  });

  it("attaches its own, whichever is served first, and a card that says no kind", () => {
    const follows = [showFollow, filmFollow];
    const target = targetOfSubject("movie:tmdb:5", follows, cacheOf(follows, []));
    expect(target?.follow).toBe(filmFollow);
    expect(target?.own(filmCard)).toBe(true);
    expect(target?.own(unsaidCard)).toBe(true);
  });
});

describe("the reassignment of a film", () => {
  it("opens nothing on the show of that number", () => {
    expect(chooser("card:movie:tmdb:5", cacheOf([showFollow], [showCard]))).toBeNull();
  });

  it("names its own acquisition beside the show's", () => {
    const cache = cacheOf([showFollow, filmFollow], [showCard, filmCard]);
    expect(chooser("follow:movie:tmdb:5", cache)).toContain("The film");
    expect(chooser("card:show:tmdb:5", cache)).toContain("The show");
  });

  it("is addressed without a kind where the card says none", () => {
    expect(chooser("card:tmdb:5", cacheOf([], [unsaidCard]))).toContain("Unsaid");
  });
});

describe("the panels addressed by a card's id and by a follow's key", () => {
  it("a film's card is not given the show's follow", () => {
    expect(resolved("acquisition", "wanted-film", cacheOf([showFollow], [filmCard])).follow).toBeNull();
  });

  it("a show's follow does not own the film's card", () => {
    const target = resolved("follow", "tmdb:5", cacheOf([showFollow], [filmCard]));
    expect(target.follow).toBe(showFollow);
    expect(target.own(filmCard)).toBe(false);
    expect(target.own(showCard)).toBe(true);
  });
});
