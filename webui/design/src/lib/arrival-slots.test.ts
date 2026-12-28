// Where a card set aside lands: « Mis de côté » alone, whichever list of the
// queue's answer holds it (m3 of maquette-blocked's reading).
//
// WHAT MAKES THIS NON-VACUOUS. The row set aside is served IN FLIGHT, the list
// `todoCards` reads and `setAsideCards` did not: it fell into « En cours »,
// drawn as moving, and into no « Mis de côté ».
import { describe, expect, it } from "vitest";
import type { QueueCard } from "./engine-queue";
import { answeringStops, drawnFor, inFlightCards, liveCards, plexCheckOwed, setAsideCards, tabHolding, todoCards, triageWait } from "./arrival-slots";

/**
 * A card on one rung.
 *
 * @param title Its title.
 * @param state The rung's state.
 * @returns The card.
 */
function card(title: string, state: string): QueueCard {
  return {
    title, secondaryLine: "", kind: "show", ids: null, poster: null,
    ladder: [{ rung: "downloading", at: null, state }] as QueueCard["ladder"],
  } as QueueCard;
}

describe("a card set aside in flight", () => {
  it("lands in « Mis de côté » and in no other list", () => {
    const aside = card("Silo", "aside");
    const queue = { blocked: [], arrivals: [], inFlight: [aside, card("Dune", "now")] };
    const lists = { now: inFlightCards(queue), todo: todoCards(queue), setAside: setAsideCards(queue) };
    expect(Object.entries(lists).filter(([, cards]) => cards.includes(aside)).map(([name]) => name))
      .toEqual(["setAside"]);
  });
});

describe("a folder several episodes share, beside other episodes of its show", () => {
  /** One episode of the show, as the server answers it: its season and episode, and what its folder holds. */
  const episodeOf = (episode: number, state: string, holds?: string[]): QueueCard => ({
    ...card("Silo", state), secondaryLine: undefined, ids: { tvdb: 403245 }, season: 1, episode,
    ...(holds === undefined ? {} : { folderHolds: holds }),
  } as unknown as QueueCard);

  // THE FOLDER'S CARD STANDS FOR NO OTHER EPISODE: read as « any card of the show », it took the place of both.
  it.each([
    ["En cours", "now", inFlightCards], // french-ok: a tab's name
    ["À traiter", "blocked", todoCards], // french-ok: a tab's name
    ["Mis de côté", "aside", setAsideCards], // french-ok: a section's name
  ] as const)("« %s » draws each of them once", (_list, state, drawn) => {
    const shared = episodeOf(2, state, ["S01E01", "S01E02"]);
    const others = [episodeOf(3, state), episodeOf(4, state)];
    const cards = drawn({ blocked: [], arrivals: [shared], inFlight: others });

    expect(cards).toHaveLength(3);
    expect(new Set(cards)).toEqual(new Set([shared, ...others]));
  });
});

describe("journeys stopped alike on the folder they share", () => {
  it("are one card of « À traiter », counted once; two folders stay two", () => {
    const on = (mediaId: string | null, journeyId: string) => ({ ...card("Drift", "blocked"), mediaId, journeyId }) as QueueCard;
    const arrivals = [on("m1", "a"), on("m1", "b"), on("m1", "c"), on("m2", "d"), on(null, "e"), on(null, "f")];
    expect(todoCards({ blocked: [], inFlight: [], arrivals }).map((one) => one.journeyId)).toEqual(["a", "d", "e", "f"]);
  });

  /** Three episodes stopped alike on one folder, each its own acquisition; the reader asked for the last. */
  const shared = (["a", "b", "c"] as const).map((journeyId, at) => ({
    ...card("Drift", "blocked"), mediaId: "m1", journeyId, acquisitionId: String(at + 1), season: 1, episode: at + 11,
  }) as unknown as QueueCard);
  const queue = { blocked: [], inFlight: [], arrivals: shared };
  const isReaders = (one: QueueCard) => one.journeyId === "c";

  it("the reader's own stands for them, where the first is", () => {
    expect(todoCards(queue, isReaders).map((one) => one.journeyId)).toEqual(["c"]);
    expect(drawnFor(queue, "1", isReaders)).toBe("3");
    expect(drawnFor(queue, "1", () => true)).toBe("1");
  });

  it("each is still stopped, with its own stop for its panel, and one for the title they share", () => {
    expect(liveCards(queue)).toHaveLength(3);
    expect(tabHolding(queue, "2")).toBe("todo");
    expect(answeringStops(queue, (one) => one.journeyId === "b").map((one) => one.journeyId)).toEqual(["b"]);
    expect(answeringStops(queue, (one) => one.title === "Drift").map((one) => one.journeyId)).toEqual(["a"]);
  });
});

describe("a tunnel stopped by an unreachable tracker", () => {
  // Ruling A of 2026-12-10: the outage is ONE card in « À traiter »; the media
  // it holds stay in « En cours », the reason on their card — a grab whose
  // torrent the tracker does not serve as much as a search it left inconclusive.
  it("stays in « En cours » and is no card of « À traiter »", () => {
    const held = {
      ...card("Silo", "now"),
      ladder: [{ rung: "grabbed", at: null, state: "waiting", reason: "tracker_unreachable", resumes: "auto",
        tracker: "c411" }] as QueueCard["ladder"],
    } as QueueCard;
    const queue = { blocked: [], arrivals: [held], inFlight: [] };
    expect({ now: inFlightCards(queue).includes(held), todo: todoCards(queue).includes(held) })
      .toEqual({ now: true, todo: false });
  });
});

describe("a film filed whose Plex check is still owed", () => {
  // The film journey: the filing removes the film's follow, and for about fifty seconds the three tabs read
  // « Rien en cours. » and « Aucun suivi. » while the tunnel waits on Plex.
  const filed = (verified: string): QueueCard => ({
    ...card("Dune", "done"),
    kind: "movie",
    ladder: [
      { rung: "shelved", at: null, state: "done" },
      { rung: "verified", at: null, state: verified },
    ] as QueueCard["ladder"],
  } as QueueCard);

  it("stays in « En cours » until Plex agrees, and is said to wait on the check", () => {
    const waiting = filed("waiting");
    const queue = { blocked: [], arrivals: [waiting], inFlight: [] };

    expect(inFlightCards(queue)).toEqual([waiting]);
    expect(plexCheckOwed(waiting)).toBe(true);
  });

  it("is no live acquisition of its medium: the library holds it", () => {
    const queue = { blocked: [], arrivals: [filed("now")], inFlight: [] };

    expect(liveCards(queue)).toEqual([]);
  });

  // Read on torrent-mate#1552: a rung « vérifié » merely
  // `pending` is a check nobody is running (a journey ended with no Plex check, the layer's folders
  // filed yesterday). Said « vérification Plex en cours », such a card stood on « En cours » for ever.
  it("is not said checking while its Plex check has not begun: nothing moves", () => {
    const notBegun = filed("pending");
    const queue = { blocked: [], arrivals: [notBegun], inFlight: [] };

    expect(plexCheckOwed(notBegun)).toBe(false);
    expect(inFlightCards(queue)).toEqual([]);
  });

  it("leaves the tab once Plex agreed", () => {
    const agreed = filed("done");
    const queue = { blocked: [], arrivals: [agreed], inFlight: [] };

    expect(inFlightCards(queue)).toEqual([]);
    expect(plexCheckOwed(agreed)).toBe(false);
  });
});

describe("a complete download the arrival watch passes by", () => {
  it.each(["kept_for_seeding", "not_own", "already_taken", "superseded"])("is said left alone for %s", (reason) => {
    const left = {
      ...card("Dune", "done"),
      ladder: [{ rung: "arrived", at: null, state: "waiting", reason, resumes: "hand" }] as QueueCard["ladder"],
    } as QueueCard;

    expect(triageWait(left)).toBe(reason);
    expect(todoCards({ blocked: [], arrivals: [], inFlight: [left] })).toEqual([left]);
  });
});
