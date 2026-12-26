// A torrent's card and its panel say what its tracker stated of freeleech when the release was taken.
//
// WHAT THIS HOLDS. A film was taken under the cost limits, its release stated freeleech, and neither its torrent's
// card nor its panel said so (film journey of 2026-12-26): `Download` served no such field. It serves `freeleech`
// now, as the grab's own search read it just before adding the torrent; an entry nothing says of wears no mark and
// prints no line. A release not stated freeleech says only that: a half-counted one is not « counted » in whole.
import { describe, expect, it } from "vitest";
import "../../i18n";
import i18next from "../../lib/unit-words";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import { factsOf } from "./panel-torrent";
import type { Download } from "./queries";
import { torrentItemMarkup } from "./torrent-card";

const [first] = DOWNLOADS as unknown as Download[];
// The seed serves no cross-seed block: an entry as the server answers it holds one, or null.
const seeded: Download = { ...first, crossSeed: null };

/** The freeleech mark of an entry's card, or null when it wears none. */
function markOf(entry: Download): string | null {
  const markup = torrentItemMarkup(entry, undefined, false, () => undefined);
  return /data-part="torrents\/freeleech"[^>]*>(?:<[^>]*>)*([^<]+)</.exec(markup)?.[1] ?? null;
}

/** The value of the panel's freeleech line, or undefined when it prints none. */
function lineOf(entry: Download): string | undefined {
  return factsOf(entry, undefined).find((line) => line.c === i18next.t("screens.torrents.panel.freeleech"))?.v;
}

describe("what the tracker stated of the release taken", () => {
  it("is a mark on the card of a release taken freeleech", () => {
    expect(markOf({ ...seeded, freeleech: true })).toBe("pris en freeleech"); // french-ok: the rendered words
  });

  it("is no mark for a counted release, nor for an entry nothing is known of", () => {
    expect(markOf({ ...seeded, freeleech: false })).toBeNull();
    expect(markOf({ ...seeded, freeleech: null })).toBeNull();
    expect(markOf(seeded)).toBeNull();
  });

  it("is a line of the panel, in both cases the tracker stated", () => {
    // french-ok: the rendered words
    expect(lineOf({ ...seeded, freeleech: true })).toBe("oui, annoncé par le tracker : ce téléchargement n'était pas compté");
    // french-ok: the rendered words
    expect(lineOf({ ...seeded, freeleech: false })).toBe("non : le tracker ne l'annonçait pas freeleech");
  });

  it("is no line where the tracker said nothing, or nothing took the entry here", () => {
    expect(lineOf({ ...seeded, freeleech: null })).toBeUndefined();
    expect(lineOf(seeded)).toBeUndefined();
  });
});
