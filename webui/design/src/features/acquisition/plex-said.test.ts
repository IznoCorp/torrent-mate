// What a card says of Plex: which medium it matched, and since when a check is under way.
//
// WHAT MAKES THIS NON-VACUOUS. « Plex l'a reconnu comme « Rebelle », pas comme ce titre » was the card of
// « Rebelle »: the two films bear one title. Each case has only the facts its sentence may lean on.
import { beforeEach, describe, expect, it } from "vitest";
import i18next from "../../i18n";
import { mediumCardMarkup, type MediumCard } from "./card-markup";

/** The words of a card, its marks and no-break spaces taken out. */
function words(card: Partial<MediumCard>): string {
  const text = mediumCardMarkup({ title: "Rebelle", kind: "movie", ids: { tmdb: 1 }, withoutPoster: true, ...card } as MediumCard);
  return text.replace(/<[^>]+>/g, " ").replace(/&#39;/g, "'").replace(/[\u00a0\s]+/g, " ");
}
const matched = (match: object) => words({ plexMatch: { title: "Rebelle", ids: { tmdb: 2 }, heldIds: { tmdb: 1 }, ...match } });

beforeEach(async () => { await i18next.changeLanguage("fr"); });

describe("a match to another medium", () => {
  it("says its title when it is another", () => {
    expect(matched({ title: "Rebecca" })).toContain("Plex l'a reconnu comme « Rebecca », pas comme ce titre."); // french-ok: rendered
  });
  it("says the years when the titles are the same", () => {
    expect(matched({ title: "REBELLE", year: 1998, heldYear: 2012 }))
      .toContain("Plex l'a reconnu comme « REBELLE » de 1998, pas comme celui de 2012."); // french-ok: rendered
  });
  it.each([{ year: 2012, heldYear: 2012 }, { year: 2012 }, {}])("says the numbers when the years do not tell them apart: %o", (years) => {
    expect(matched(years)).toContain("Plex l'a reconnu comme un autre « Rebelle » : TMDB 2 dans Plex, TMDB 1 ici."); // french-ok: rendered
  });
  it("says it is another when nothing more is known", () => {
    expect(matched({ ids: null })).toContain("Plex l'a reconnu comme un autre média du même titre."); // french-ok: rendered
  });
});

describe("a check under way", () => {
  const ladder = [{ rung: "shelved", state: "done" }, { rung: "verified", state: "waiting" }] as MediumCard["ladder"];
  const at = (hour: number, minute: number) => new Date(2026, 11, 29, hour, minute).getTime() / 1000;

  it("says since when, and when its answer comes at the latest", () => {
    expect(words({ ladder, plexCheck: { since: at(14, 31), until: at(14, 33) } }))
      .toContain("vérification Plex en cours depuis 14 h 31. Réponse au plus tard à 14 h 33."); // french-ok: rendered
  });
  it("promises no time while it waits its turn", () => {
    expect(words({ ladder, plexCheck: { since: at(14, 31) } }))
      .toContain("vérification Plex demandée à 14 h 31, elle attend son tour."); // french-ok: rendered
  });
});
