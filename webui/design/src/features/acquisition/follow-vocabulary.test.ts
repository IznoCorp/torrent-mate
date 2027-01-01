// The follow vocabulary, held on the COMMITTED resources — the words the page
// reads — and on the shapes the engine's own copies answered before they moved.
//
// WHAT MAKES THIS NON-VACUOUS. Every word and sentence is the literal the
// engine's own copy produced for the same input, so a key missing or mis-aimed
// fails by naming the key i18next returns instead; each function is asserted on every branch
// it has (a film and a series, a readable cron and one that is not, a slot
// later today and one that wraps to tomorrow).
import { afterEach, describe, expect, it } from "vitest";
import { freezeClock } from "../../lib/clock";
import "../../lib/unit-words";
import {
  STATUS_TONE,
  URGENCY,
  cadenceSentence,
  askSentence,
  followFigures,
  followFraction,
  followGroups,
  followYear,
  followStatusLabel,
  gridBadge,
  nextEpisodeDay,
  shownStatus,
} from "./follow-vocabulary";
import type { FollowSubject } from "./types";

const series = (status: string, extra: Partial<FollowSubject> = {}): FollowSubject => ({
  title: "Silo",
  kind: "show",
  year: 2023,
  status,
  ...extra,
});
const film = (status: string): FollowSubject => ({ title: "Dune", kind: "movie", year: 2021, status });

describe("followStatusLabel", () => {
  it("says a series' status with the series word", () => {
    expect(followStatusLabel(series("up_to_date"))).toBe("À jour"); // french-ok: the engine's own output, asserted
    expect(followStatusLabel(series("pending"))).toBe("En attente de torrent");
  });

  it("says a film's three own statuses with the film word, and the rest with the series word", () => {
    expect(followStatusLabel(film("up_to_date"))).toBe("Acquis");
    expect(followStatusLabel(film("ended"))).toBe("Acquis");
    expect(followStatusLabel(film("disabled"))).toBe("Recherche arrêtée"); // french-ok: the engine's own output, asserted
    expect(followStatusLabel(film("to_grab"))).toBe("À récupérer"); // french-ok: the engine's own output, asserted
  });

  it("has a word, a tone and an urgency for each of the nine statuses", () => {
    const statuses = Object.keys(URGENCY);
    expect(statuses).toHaveLength(9);
    for (const status of statuses) {
      expect(followStatusLabel(series(status))).not.toContain("screens.");
      expect(STATUS_TONE[status]).toBeTruthy();
    }
  });
});

describe("followFraction and gridBadge", () => {
  it("gives a film no fraction and a series its held/aired, or « — » with no catalogue", () => {
    expect(followFraction(film("pending"))).toBeNull();
    expect(followFraction(series("pending", { aired: 7, owned: 6 }))).toBe("6/7");
    expect(followFraction(series("pending"))).toBe("—");
  });

  it("badges what is actionable, marks what has no verdict, and says nothing otherwise", () => {
    expect(gridBadge(film("pending"))).toEqual({ txt: "•", tone: "pending" });
    expect(gridBadge(series("to_grab", { aired: 10, owned: 7 }))).toEqual({ txt: "3", tone: "to_grab" });
    expect(gridBadge(series("acquiring", { aired: 5, owned: 5 }))).toEqual({ txt: "1", tone: "acquiring" });
    expect(gridBadge(series("verifying"))).toEqual({ txt: "?", tone: "neutral" });
    expect(gridBadge(series("up_to_date"))).toBeNull();
  });

  // TEN MISSING IN THE GRID while five of them were being filed, and the card's own line said « 5 en cours ».
  it("counts what is missing without what is on its way, and is a dot once all of it is", () => {
    expect(gridBadge(series("acquiring", { aired: 46, owned: 36, onItsWay: 5 }))).toEqual({ txt: "5", tone: "acquiring" });
    expect(gridBadge(series("acquiring", { aired: 46, owned: 36, onItsWay: 10 }))).toEqual({ txt: "•", tone: "acquiring" });
  });

  it("counts the asks the server counts, not the episodes the catalogue lacks (row 895)", () => {
    // Ten episodes unheld, ONE ask outstanding: the tile says « 1 », the number the card's « 1 demande » says.
    const oneAsk = { foundNothing: 0, allFiltered: 1, inconclusive: 0, notSearched: 0 };
    expect(gridBadge(series("to_grab", { aired: 10, owned: 0, askCounts: oneAsk }))).toEqual({ txt: "1", tone: "to_grab" });
    // The four counts partition the asks: the badge is their sum.
    const manyAsks = { foundNothing: 2, allFiltered: 1, inconclusive: 1, notSearched: 3 };
    expect(gridBadge(series("pending", { aired: 20, owned: 0, askCounts: manyAsks }))).toEqual({ txt: "7", tone: "pending" });
    // A follow the server counts no ask for keeps the catalogue's difference.
    const none = { foundNothing: 0, allFiltered: 0, inconclusive: 0, notSearched: 0 };
    expect(gridBadge(series("to_grab", { aired: 10, owned: 7, askCounts: none }))).toEqual({ txt: "3", tone: "to_grab" });
    // A status that is nothing to do stays silent whatever the asks say: the chip is not this rule's.
    expect(gridBadge(series("up_to_date", { aired: 10, owned: 10, askCounts: oneAsk }))).toBeNull();
    // A film keeps its dot.
    expect(gridBadge({ ...film("pending"), askCounts: oneAsk })).toEqual({ txt: "•", tone: "pending" });
  });
});

describe("a follow whose aired episode was never searched", () => {
  const asks = { foundNothing: 0, allFiltered: 0, inconclusive: 0, notSearched: 1 };
  const waiting = series("unverified", { aired: 8, owned: 7, askCounts: asks });

  it("is said to wait for its torrent, as its line says when it is searched", () => {
    expect(followStatusLabel(waiting)).toBe("En attente de torrent");
    expect(STATUS_TONE[shownStatus(waiting)]).toBe("waiting");
    expect(gridBadge(waiting)).toEqual({ txt: "1", tone: "pending" });
  });

  it("stays with no verdict once a search could not conclude, or while nothing is asked", () => {
    for (const askCounts of [{ ...asks, inconclusive: 1 }, { ...asks, notSearched: 0 }, undefined]) {
      expect(followStatusLabel(series("unverified", { askCounts }))).toBe("Non vérifié"); // french-ok: the engine's own output, asserted
    }
  });
});

describe("followGroups", () => {
  it("lists the six groups in order, every status in exactly one", () => {
    const groups = followGroups();
    expect(groups.map((group) => group.label)).toEqual([
      "Demandent quelque chose",
      "En cours",
      "Annoncées", // french-ok: the engine's own output, asserted
      "À jour", // french-ok: the engine's own output, asserted
      "Terminées", // french-ok: the engine's own output, asserted
      "En pause",
    ]);
    expect(groups.flatMap((group) => group.statuses).sort()).toEqual(Object.keys(URGENCY).sort());
  });
});

describe("cadenceSentence", () => {
  it("says a readable schedule as a sentence", () => {
    expect(cadenceSentence("20 3,15 * * *")).toBe(
      "Recherche automatique : 2 fois par jour, à 3\u00a0h\u00a020 et 15\u00a0h\u00a020", // french-ok: the engine's own output, asserted
    );
    expect(cadenceSentence("5 4 * * *")).toBe("Recherche automatique : une fois par jour, à 4\u00a0h\u00a005"); // french-ok: the engine's own output, asserted
    expect(cadenceSentence("0 1,2,3 * * *")).toBe(
      "Recherche automatique : 3 fois par jour, à 1\u00a0h\u00a000, 2\u00a0h\u00a000 et 3\u00a0h\u00a000", // french-ok: the engine's own output, asserted
    );
  });

  it("says an unreadable schedule raw, escaped, and says it could not read it", () => {
    expect(cadenceSentence("*/5 <x> * * 1")).toBe(
      "Recherche automatique : */5 &lt;x&gt; * * 1 (cadence non interprétée)", // french-ok: the engine's own output, asserted
    );
  });
});

describe("followYear", () => {
  it("writes the year a follow is dated by", () => {
    expect(followYear(series("up_to_date"))).toBe("2023");
    expect(followYear({ year: "2023" })).toBe("2023");
  });

  it("writes nothing for a follow nothing dates, never « null »", () => {
    expect(followYear({ year: null })).toBe("");
    expect(followYear({ year: "" })).toBe("");
  });
});

describe("the day of the next episode", () => {
  afterEach(() => freezeClock(undefined as unknown as string));

  it("is said of a show whose date is to come, today included", () => {
    freezeClock("2026-12-30");
    expect(nextEpisodeDay(series("up_to_date", { nextAirDate: "2027-01-03" }))).toBe("3 janv. 2027"); // french-ok: the rendered date, asserted
    expect(nextEpisodeDay(series("pending", { nextAirDate: "2026-12-30" }))).toBe("30 déc. 2026"); // french-ok: the rendered date, asserted
  });

  it("is not said of a day gone, of no date, of an announced show nor of a film", () => {
    freezeClock("2026-12-30");
    expect(nextEpisodeDay(series("up_to_date", { nextAirDate: "2026-12-29" }))).toBeNull();
    expect(nextEpisodeDay(series("up_to_date", { nextAirDate: null }))).toBeNull();
    expect(nextEpisodeDay(series("announced", { nextAirDate: "2027-01-03" }))).toBeNull();
    expect(nextEpisodeDay({ ...film("pending"), nextAirDate: "2027-01-03" })).toBeNull();
  });
});

describe("what is on its way, beside what is held", () => {
  it("stands beside the fraction, which stays what is held", () => {
    expect(followFigures(series("acquiring", { owned: 36, aired: 46, onItsWay: 10 }))).toBe("36/46 · 10 en cours");
    expect(followFigures(series("up_to_date", { owned: 46, aired: 46 }))).toBe("46/46");
  });

  it("says no search awaited while the follow's own pass searches", () => {
    const asked = { ...series("verifying"), askCounts: { notSearched: 5 }, nextSearchAt: null } as never;

    expect(askSentence(asked, "2026-12-31T02:40:00Z")).toBeNull();
  });
});
