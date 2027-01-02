// The short word of a search and its sentence name ONE reason (read on dev, 2026-12-30).
//
// WHAT MAKES THIS NON-VACUOUS. A card said « 1 conforme au profil, pas meilleure que la version en place » beside the
// chip « hors profil et au-dessus de 0,18 Go »: each picked its reason by itself. Every pair of causes a search can
// store is read here through both, and what each must say is written out from the product's order: a better release the
// title's profile set aside, none better than the copy in place, a year no name states, then what refused the rest.
import { beforeAll, describe, expect, it } from "vitest";
import i18next from "../i18n";
import type { components } from "../contract/types";
import { costDoor, costDoorBesideProfile, filteredWord, outcomeSentence } from "./follow-outcome";

type Follow = components["schemas"]["Follow"];

const PROFILE = ["language", "resolution", "source", "codec", "track", "stereo_3d"];
const LIMITS = ["over_size", "not_freeleech"];
const NOT_THE_MEDIUM = [
  "not_video", "disc", "extras", "recorded", "too_small", "adult", "identity", "not_the_season", "not_the_episode",
];
const CAUSES = [
  "better_off_profile", "not_better", "year", "undersized", "held_copy", "title", "seeders", "tried", "removed", ...PROFILE, ...LIMITS, ...NOT_THE_MEDIUM,
];
const PAIRS = CAUSES.flatMap((one, at) => CAUSES.slice(at).map((other) => [one, other] as const));

/** What the word is, and what the sentence says (and never says) beside it. */
type Said = { word: string; says: RegExp; never?: RegExp };

const LIMIT_WORDS: Record<string, string> = {
  over_size: "au-dessus de 0,18 Go", // french-ok: the rendered word, asserted
  not_freeleech: "hors freeleech", // french-ok: the rendered word, asserted
};
// french-ok: the rendered sentences, asserted
const LIMIT_SAID: Record<string, RegExp> = { over_size: /taille maximale \(0,18 Go\)/, not_freeleech: /hors freeleech sur c411/i };

/** The reason that matters for a pair, written from the product's order. */
function expected(pair: readonly string[]): Said {
  const has = (cause: string) => pair.includes(cause);
  // french-ok: the rendered words and sentences, asserted
  if (has("better_off_profile")) return { word: "hors profil", says: /écartée?s? par le profil/ };
  // french-ok: idem
  if (has("not_better")) return { word: "rien de mieux", says: /meilleure que la version en place/ };
  // french-ok: idem
  if (has("year")) return { word: "année non dite", says: /ne dit (pas )?l'année/ };
  // french-ok: idem
  if (has("undersized")) return { word: "trop légère pour sa durée", says: /à vous de juger/ };
  const left = pair.filter((cause) => cause !== "held_copy" && cause !== "title");
  if (left.length === 0) {
    return has("held_copy") ? { word: "rien de mieux", says: /la version déjà en place/i } // french-ok: idem
      : { word: "rien qui corresponde", says: /d'un autre film/, never: /profil/ }; // french-ok: idem
  }
  const limits = [...new Set(left.filter((cause) => LIMITS.includes(cause)))];
  const off = left.some((cause) => PROFILE.includes(cause));
  if (limits.length > 0 && left.every((cause) => LIMITS.includes(cause) || PROFILE.includes(cause))) {
    const [limit] = limits;
    return { word: off ? `hors profil et ${LIMIT_WORDS[limit]}` : LIMIT_WORDS[limit], says: LIMIT_SAID[limit] }; // french-ok: idem
  }
  // THE ONE DEMAND THAT REFUSED THEM ALL is named as its sentence names it.
  const sole = left.length === left.filter((cause) => cause === left[0]).length ? left[0] : null;
  if (sole === "language") return { word: "aucune en français", says: /aucune? en français|pas en français/ }; // french-ok: idem
  if (sole === "stereo_3d") return { word: "en 3D", says: /en 3D/ };
  // french-ok: idem
  if (off) return { word: "hors profil", says: /profil|en français|gardée? pour ce titre|en 3D/ };
  // french-ok: idem
  if (left.every((cause) => cause === "seeders")) return { word: "pas assez de sources", says: /assez de sources/, never: /profil/ };
  // french-ok: idem
  if (left.every((cause) => cause === "removed")) return { word: "téléchargement retiré", says: /téléchargement a été retiré/, never: /essayée|partage|sources/ };
  // french-ok: idem
  if (left.every((cause) => cause === "tried" || cause === "removed")) return { word: "déjà essayée", says: /déjà essayées?/, never: /profil|sources/ };
  return { word: "rien qui corresponde", says: /./, never: /profil/ }; // french-ok: idem
}

/** A follow whose last search refused one release for each cause of the pair, two for one cause twice. */
function refusedFor([one, other]: readonly [string, string]): Follow {
  const causes = one === other ? [{ cause: one, count: 2 }] : [{ cause: one, count: 1 }, { cause: other, count: 1 }];
  return {
    title: "LOLA", searches: 1, allFiltered: true,
    searchRefusals: { rawCount: 2, causes, acceptedAudio: ["VF"], maxReleaseSizeDecimalGigabytes: 0.18, freeleechOnlyTrackers: ["c411"] },
  } as unknown as Follow;
}

beforeAll(async () => {
  await i18next.changeLanguage("fr");
});

describe("one search, one reason", () => {
  it.each(PAIRS)("%s and %s: the word and the sentence name the same", (...pair) => {
    const follow = refusedFor(pair);
    const { word, says, never } = expected(pair);
    const sentence = outcomeSentence(follow, i18next.t);

    expect(filteredWord(follow.searchRefusals, i18next.t)).toBe(word);
    expect(sentence).toMatch(says);
    if (never !== undefined) expect(sentence).not.toMatch(never);
    // EVERY CAUSE A PERSON CAN ACT ON IS NAMED WITH ITS COUNT, where two share the releases found.
    expect(sentence).not.toContain(i18next.t("screens.acquisition.noConformRelease"));
    // The door opens the limit that was named, and none where another reason was.
    const door = costDoor(follow.searchRefusals, i18next.t) ?? costDoorBesideProfile(follow.searchRefusals, i18next.t);
    expect(door !== null).toBe(Object.values(LIMIT_WORDS).some((limit) => word.includes(limit)));
  });

  it("says none better where a ceiling and the profile refused others beside it: the card it was read on", () => {
    const refusals = {
      rawCount: 3, acceptedAudio: ["VF"], maxReleaseSizeDecimalGigabytes: 0.18,
      causes: [{ cause: "not_better", count: 1 }, { cause: "language", count: 1 }, { cause: "over_size", count: 1 }],
    } as unknown as Follow["searchRefusals"];
    expect(filteredWord(refusals, i18next.t)).toBe("rien de mieux"); // french-ok: the rendered word, asserted
    expect(costDoorBesideProfile(refusals, i18next.t)).toBeNull();
  });
});
