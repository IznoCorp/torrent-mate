// A film that is not out yet says when it is (row 813): « Sortie prévue le … » on its follow's chip and panel,
// « Annoncé, date inconnue » when the provider names no date, and no next search is promised before the release.
// A show's « Annoncé · date » is unchanged.
import { describe, expect, it } from "vitest";
import "../../lib/unit-words";
import { awaitedReleaseLabel, followStatusLabel, nextSearchSentence } from "./follow-vocabulary";
import type { FollowSubject } from "./types";

const film = (extra: Partial<FollowSubject>): FollowSubject => ({ title: "Dune 3", kind: "movie", year: 2027, status: "announced", ...extra });

describe("a film whose release is ahead", () => {
  it("says its release date in place of a status", () => {
    expect(followStatusLabel(film({ releaseDate: "2027-03-12" }))).toBe("Sortie prévue le 12 mars 2027"); // french-ok: the catalogue's own words, asserted
  });

  it("says the provider names no date", () => {
    expect(followStatusLabel(film({ releaseUndated: true }))).toBe("Annoncé, date inconnue"); // french-ok: the catalogue's own words, asserted
  });

  it("says the same words for the queue's card", () => {
    expect(awaitedReleaseLabel({ releaseDate: "2027-03-12" })).toBe("Sortie prévue le 12 mars 2027"); // french-ok: the catalogue's own words, asserted
    expect(awaitedReleaseLabel({})).toBe("Annoncé, date inconnue"); // french-ok: the catalogue's own words, asserted
  });

  // The four films carried from v0 (2026-12-30): « date inconnue » was said of dates nobody had asked for.
  it("says a date nobody read yet is not read, never unknown", () => {
    const unread = { releaseUndated: true, releaseUnread: true };
    expect(followStatusLabel(film(unread))).toBe("Annoncé, date pas encore lue"); // french-ok: the catalogue's own words, asserted
    expect(awaitedReleaseLabel(unread)).toBe("Annoncé, date pas encore lue"); // french-ok: the catalogue's own words, asserted
    expect(nextSearchSentence({ status: "disabled", ...unread }, null)).toMatch(/^Annoncé, date pas encore lue/); // french-ok: the catalogue's own words, asserted
  });

  it("promises no search before the release, whatever the scheduler's next fire", () => {
    const fire = "2026-12-26T15:40:00Z";
    expect(nextSearchSentence({ releaseDate: "2027-03-12" }, fire)).toBe("Pas de recherche automatique avant la sortie."); // french-ok: the catalogue's own words, asserted
    expect(nextSearchSentence({ releaseDate: "2027-03-12" }, undefined)).toBe("Pas de recherche automatique avant la sortie."); // french-ok: the catalogue's own words, asserted
  });
});

describe("what is unchanged", () => {
  it("keeps an announced show's first air date", () => {
    expect(followStatusLabel({ title: "Silo", kind: "show", year: 2023, status: "announced", nextAirDate: "2027-01-05" }))
      .toBe("Annoncé · 5 janv. 2027"); // french-ok: the catalogue's own words, asserted
  });

  it("keeps a released film's own words", () => {
    expect(followStatusLabel({ title: "Dune", kind: "movie", year: 2021, status: "pending" })).toBe("En attente de torrent"); // french-ok: the catalogue's own words, asserted
  });
});
