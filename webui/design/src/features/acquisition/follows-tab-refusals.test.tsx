// What a follow's card says when its last search kept nothing, one test per sentence, each from its
// own invented follow (`mocks/refused-follow-samples.ts`, row 857).
//
// WHAT MAKES THIS NON-VACUOUS. Before row 857 a search whose releases all lacked French audio, and a search the
// trackers answered with nothing, both read « Cherché, rien trouvé. » or « Aucune release conforme au profil. »: the
// card never said how many were found nor what refused them. The sentences are written out here, never read back
// from fr.json, so a key that drifts from the ruled words fails.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeAll, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { heldRights } from "../../lib/account";
import { actsMarkup } from "./acts-markup.test-support";
import {
  REFUSED_SHOW_SEARCHED_AT,
  refusedFollow,
  type RefusedFollow,
} from "../../mocks/refused-follow-samples";
import { momentOf } from "../../lib/clock";
import { refusalVerdict } from "../../lib/follow-outcome";
import type { Follow } from "./types";

const held = vi.hoisted(() => ({ follows: [] as unknown[] }));

vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useFollows: () => ({ data: held.follows, error: null, isError: false }),
  useGrabNextSearch: () => ({ data: null }),
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({
    phase: "ready",
    scen: "",
    followMode: "list",
    pill: "tout",
    filter: "",
  }),
  useStoreContent: () => 0,
}));
vi.mock("../../lib/account", async (importOriginal) => {
  const rights = {
    known: true,
    id: "a",
    forbidden: [],
    holds: () => true,
    holdsAny: () => true,
  };
  return {
    ...(await importOriginal<typeof import("../../lib/account")>()),
    useRights: () => rights,
    heldRights: () => rights,
  };
});

/** The tab's markup with a sample follow, or the follow given, alone. */
async function markupOf(which: RefusedFollow | Follow): Promise<string> {
  const { FollowsTab } = await import("./follows-tab");
  held.follows = [
    typeof which === "string" ? refusedFollow(which) : which,
  ] satisfies Follow[];
  // WHAT ITS ROW ASKS IS ITS PANEL'S, read after the row.
  const { followActs } = await import("./follow-acts");
  return renderToStaticMarkup(createElement(FollowsTab))
    + actsMarkup(held.follows.flatMap((one) => followActs(one as Follow, heldRights())));
}

/** The tab's visible text with a sample follow, or the follow given, whitespace folded. */
async function textOf(which: RefusedFollow | Follow): Promise<string> {
  return (await markupOf(which))
    .replace(/<[^>]*>/g, " ")
    .replace(/&#x27;/g, "'")
    .replace(/\s+/g, " ");
}

beforeAll(async () => {
  await i18next.changeLanguage("fr");
});

describe("a film's request another film came for", () => {
  it("names the film that came, and searches again on a tap", async () => {
    const strayed = { ...refusedFollow("frenchOnly"), searchRefusals: undefined, answeredBy: "Quiet Quay (2019)" } as Follow;
    // french-ok: the sentence, answeredBy
    expect(await textOf(strayed)).toContain("Le fichier reçu pour ce film était «\u00a0Quiet Quay (2019)\u00a0». Ce film n'est ni dans la médiathèque ni recherché.".replace(/\s+/g, " "));
    const markup = await markupOf(strayed);
    expect(markup).toContain(`data-follow="${strayed.title}"`);
    expect(markup).toContain("data-follow-ids=");
    expect(markup).not.toContain("data-profile=");
    expect(await textOf(strayed)).toContain("Non recherché"); // french-ok: the card's status word
  });
});

describe("a follow let off the French-only rule", () => {
  it("says so on its card, and only on its card", async () => {
    const follow = refusedFollow("frenchOnly");
    expect(await markupOf(follow)).not.toContain("VOSTFR acceptée"); // french-ok: the card's label
    expect(await markupOf({ ...follow, subtitlesAccepted: true })).toContain("VOSTFR acceptée"); // french-ok: the card's label
  });
});

describe("a follow's card whose last search kept nothing", () => {
  it("acq-refused-french-only: says how many were found and that none is in French", async () => {
    const text = await textOf("frenchOnly");
    // french-ok: the ruled sentence, refused.language.vf_other, ended as a sentence before the next one
    expect(text).toContain("3 trouvées, aucune en français.");
    expect(text).not.toContain("Aucune release conforme au profil."); // french-ok: the sentence it replaces
  });

  it("acq-refused-french-or-subtitles: says one was found, in the singular, neither French nor VOSTFR", async () => {
    // french-ok: the ruled sentence, refused.language.vfVostfr_one
    expect(await textOf("frenchOrSubtitles")).toContain("1 trouvée, aucune en français ni en VOSTFR");
  });

  it("acq-refused-profile-languages: says none is in the languages the profile accepts", async () => {
    // french-ok: the ruled sentence, refused.language.profile_other
    expect(await textOf("profileSet")).toContain("2 trouvées, aucune dans les langues acceptées par le profil");
  });

  it("acq-nothing-on-trackers: says the trackers returned nothing, never « rien trouvé »", async () => {
    const text = await textOf("nothingOnTrackers");
    expect(text).toContain("Aucune release trouvée sur les trackers"); // french-ok: the ruled sentence
    expect(text).not.toContain("Cherché, rien trouvé."); // french-ok: the bare sentence it replaces
  });

  it("acq-refused-show-row: on a show, names the row searched and its hour", async () => {
    const moment = momentOf(REFUSED_SHOW_SEARCHED_AT).replace(/\s+/g, " ");
    // french-ok: the ruled prefix and sentence, lastRefusedSearch and refused.language.vf_other
    expect(await textOf("showRow")).toContain(`Dernière recherche, S02E03, ${moment} : 4 trouvées, aucune en français`);
  });

  it("offers the quality profile where every release found was refused for its audio", async () => {
    expect(await markupOf("frenchOnly")).toContain(
      'data-profile="Quiet Harbour"',
    );
  });

  it("offers no profile where the trackers returned nothing: the profile is not the way out", async () => {
    expect(await markupOf("nothingOnTrackers")).not.toContain("data-profile=");
  });

  it("says today's sentence, not the language one, where the language refused only some of the releases", async () => {
    // Three found, two refused for their audio, the third by a filter that names no cause yet: the language did
    // not refuse them all, so the card must not say « aucune en français ».
    const partly = {
      ...refusedFollow("frenchOnly"),
      searchRefusals: {
        rawCount: 3,
        causes: [{ cause: "language" as const, count: 2 }],
        acceptedAudio: ["VF" as const],
      },
    } satisfies Follow;
    const text = await textOf(partly);
    expect(text).toContain("Aucune release conforme au profil."); // french-ok: today's sentence, noConformRelease
    expect(text).not.toContain("trouvées"); // french-ok: the language sentence it must not say
    expect(await markupOf(partly)).not.toContain("data-profile=");
  });

  it("acq-refused-other-film: says every release found is of another film, and offers no profile (row 970)", async () => {
    // french-ok: the ruled sentence, refused.title.anotherFilm_other, ended as a sentence before the next one
    expect(await textOf("otherFilm")).toContain("3 trouvées, toutes d'un autre film.");
    expect(await markupOf("otherFilm")).not.toContain("data-profile=");
  });

  it("says the singular where one release found is of another film", async () => {
    const one = {
      ...refusedFollow("otherFilm"),
      searchRefusals: {
        rawCount: 1,
        causes: [{ cause: "title" as const, count: 1 }],
        acceptedAudio: ["VF" as const],
      },
    } satisfies Follow;
    // french-ok: the ruled sentence, refused.title.anotherFilm_one
    expect(await textOf(one)).toContain("1 trouvée, d'un autre film.");
  });

  it("acq-refused-other-film-and-language: counts what remains once the other films are set aside (row 970)", async () => {
    // Five found, three of another film: of the two left, none is in French. The profile is the way out of those two.
    const text = await textOf("otherFilmAndLanguage");
    expect(text).toContain("2 trouvées, aucune en français."); // french-ok: the ruled sentence, refused.language.vf_other
    expect(text).not.toContain("5 trouvées"); // french-ok: the count it must not say
    expect(await markupOf("otherFilmAndLanguage")).toContain(
      'data-profile="Amber Quay"',
    );
  });

  it("keeps today's sentence where the title and the language together leave a release unexplained (row 970)", async () => {
    // Five found: one of another film, two without French, two refused by a filter that names no cause yet.
    const unexplained = {
      ...refusedFollow("otherFilmAndLanguage"),
      searchRefusals: {
        rawCount: 5,
        causes: [
          { cause: "title" as const, count: 1 },
          { cause: "language" as const, count: 2 },
        ],
        acceptedAudio: ["VF" as const],
      },
    } satisfies Follow;
    const text = await textOf(unexplained);
    expect(text).toContain("Aucune release conforme au profil."); // french-ok: today's sentence, noConformRelease
    expect(text).not.toContain("trouvées"); // french-ok: the sentences it must not say
    expect(await markupOf(unexplained)).not.toContain("data-profile=");
  });

  /** A film follow whose last search read `rawCount` releases, refused as `causes` say. */
  const refusedFor = (
    rawCount: number,
    causes: NonNullable<Follow["searchRefusals"]>["causes"],
    more: Partial<Follow> = {},
  ): Follow => ({
    ...refusedFollow("frenchOnly"),
    searchRefusals: { rawCount, causes, acceptedAudio: ["VF"] },
    ...more,
  });

  it("says every release found is under the resolution the profile asks for, and offers the profile", async () => {
    const floor = refusedFor(2, [{ cause: "resolution", count: 2 }]);
    // french-ok: the sentence, refused.resolution.belowProfile_other
    expect(await textOf(floor)).toContain("2 trouvées, aucune à la résolution demandée par le profil.");
    expect(await markupOf(floor)).toContain('data-profile="Quiet Harbour"');
  });

  it("offers another quality in one tap where a replacement found nothing better", async () => {
    const nothing = refusedFor(10, [{ cause: "not_better", count: 10 }], { replacing: true });
    const markup = await markupOf(nothing);
    expect(markup).toContain('data-profile="Quiet Harbour"');
    expect(await textOf(nothing)).toContain(i18next.t("screens.acquisition.anotherQuality"));
    // NOTHING IS BEING REPLACED: nothing to want otherwise.
    expect(await markupOf(refusedFor(10, [{ cause: "not_better", count: 10 }]))).not.toContain("data-profile=");
  });

  it.each(["source", "codec", "track"] as const)("says the title's own %s refused every release, and offers its profile", async (cause) => {
    const kept = refusedFor(2, [{ cause, count: 2 }]);
    expect(await textOf(kept)).toContain(i18next.t(`screens.acquisition.refused.${cause}.notKept`, { count: 2 }));
    expect(await markupOf(kept)).toContain('data-profile="Quiet Harbour"');
  });

  it("says on its card that a title changes the profile for itself", async () => {
    const words = i18next.t("surfaces.card.profileOverridden");
    expect(await markupOf(refusedFollow("frenchOnly"))).not.toContain(words);
    expect(await markupOf({ ...refusedFollow("frenchOnly"), profileOverride: { codecs: ["x264"] } })).toContain(words);
  });

  it("says a replacement found nothing better than the copy in place, and offers no profile (row 1012)", async () => {
    const notBetter = refusedFor(2, [{ cause: "not_better", count: 2 }]);
    // french-ok: the sentence, refused.not_better.none_other
    expect(await textOf(notBetter)).toContain("2 conformes au profil, aucune meilleure que la version en place.");
    expect(await markupOf(notBetter)).not.toContain("data-profile=");
  });

  it("says a better version its own profile set aside, never « none better », and offers the profile", async () => {
    const setAside = refusedFor(4, [{ cause: "not_better", count: 2 }, { cause: "better_off_profile", count: 1 }, { cause: "source", count: 1 }]);
    const text = await textOf(setAside);
    expect(text).toContain(i18next.t("screens.acquisition.refused.better_off_profile.setAside", { count: 1 }));
    expect(text).not.toContain("aucune meilleure"); // french-ok: refused.not_better.none
    expect(await markupOf(setAside)).toContain('data-profile="Quiet Harbour"');
  });

  it("says the only release found is the copy already in place, never an outage nor the profile", async () => {
    const text = await textOf(refusedFor(1, [{ cause: "held_copy", count: 1 }]));
    // french-ok: the sentence, refused.held_copy.only_one
    expect(text).toContain("1 conforme au profil : c'est la version déjà en place.");
  });

  it("says the releases kept for a pick, never the copy in place found beside them", async () => {
    const kept = await textOf(refusedFor(3, [{ cause: "held_copy", count: 1 }, { cause: "year", count: 2 }]));
    // french-ok: the sentence, refused.year.notStated
    expect(kept).toContain("2 conformes au profil, mais aucun nom ne dit l'ann\u00e9e");
  });

  it("says it of the releases the profile kept, whatever the profile refused beside them (row 1012)", async () => {
    // Five found: three without French, two the profile keeps and the ranking does not score above the copy.
    const mixed = refusedFor(5, [{ cause: "language", count: 3 }, { cause: "not_better", count: 1 }]);
    const text = await textOf(mixed);
    // french-ok: the sentence, refused.not_better.none_one
    expect(text).toContain("1 conforme au profil, pas meilleure que la version en place.");
    expect(text).not.toContain("Aucune release conforme au profil."); // french-ok: the sentence it replaces
  });

  it("says the one release found is in 3D, and offers the profile that excludes it", async () => {
    const stereo = refusedFor(1, [{ cause: "stereo_3d", count: 1 }]);
    expect(await textOf(stereo)).toContain("1 trouvée, en 3D."); // french-ok: the sentence, refused.stereo_3d.only_one
    expect(await markupOf(stereo)).toContain('data-profile="Quiet Harbour"');
  });

  it("says a dead swarm with its count, never « n'a rien conclu », and offers no profile", async () => {
    // The seeders minimum is no demand of the quality profile: the search read three releases and none can be served.
    const starved = refusedFor(3, [{ cause: "seeders", count: 3 }], {
      allFiltered: false,
      searchInconclusive: true,
    });
    const text = await textOf(starved);
    expect(text).toContain("3 trouvées, aucune avec assez de sources."); // french-ok: the sentence, refused.seeders.tooFew_other
    expect(text).not.toContain("La dernière recherche n'a rien conclu."); // french-ok: the sentence it replaces
    expect(await markupOf(starved)).not.toContain("data-profile=");
  });

  // THE RELEASES KEPT FOR A PICK STAY LISTED through a search that concluded nothing: so does the way to them.
  it("keeps the door to the releases kept for a pick after a search that concluded nothing", async () => {
    const kept = refusedFor(2, [{ cause: "year", count: 2 }], {
      status: "unverified", allFiltered: undefined, searchInconclusive: true,
    });
    expect(await markupOf(kept)).toContain('data-releases="Quiet Harbour"');
    expect(await textOf(kept)).not.toContain(i18next.t("screens.acquisition.refused.year.notStated", { count: 2 }));
  });

  it.each([
    // french-ok: the sentence, refused.not_video.only_other
    ["not_video", "2 trouvées, aucune n'est une vidéo."],
    // french-ok: the sentence, refused.disc.only_other
    ["disc", "2 trouvées, toutes des copies de disque que Plex ne lit pas."],
    ["extras", "2 trouvées, toutes uniquement des bonus."], // french-ok: the sentence, refused.extras.only_other
    ["recorded", "2 trouvées, toutes filmées en salle."], // french-ok: the sentence, refused.recorded.only_other
    // french-ok: the sentence, refused.too_small.only_other
    ["too_small", "2 trouvées, toutes bien trop petites pour la qualité annoncée."],
    ["adult", "2 trouvées, toutes pour adultes."], // french-ok: the sentence, refused.adult.only_other
    ["identity", "2 trouvées, toutes d'un autre titre."], // french-ok: the sentence, refused.identity.anotherMedium_other
  ] as const)(
    "says the cause %s where it refused every release found",
    async (cause, sentence) => {
      const refused = refusedFor(2, [{ cause, count: 2 }]);
      expect(await textOf(refused)).toContain(sentence);
      expect(await markupOf(refused)).not.toContain("data-profile=");
    },
  );

  it("says how many are discs and how many extras alone, where they share every release found", async () => {
    const mixed = refusedFor(6, [
      { cause: "title", count: 1 },
      { cause: "disc", count: 3 },
      { cause: "extras", count: 2 },
    ]);
    // french-ok: the sentence, refused.several and its parts
    expect(await textOf(mixed)).toContain("5 trouvées : 3 copies de disque que Plex ne lit pas, 2 avec uniquement des bonus.");
    expect(await markupOf(mixed)).not.toContain("data-profile=");
    await i18next.changeLanguage("en");
    const english = refusalVerdict(mixed.searchRefusals!, i18next.t);
    await i18next.changeLanguage("fr");
    expect(english).toBe("5 found: 3 disc copies that Plex does not play, 2 with extras only");
  });

  it("does not call every release a disc where the language refused one of them", async () => {
    const shared = refusedFor(3, [{ cause: "disc", count: 2 }, { cause: "language", count: 1 }]);
    // french-ok: the sentence, refused.several and its parts
    expect(await textOf(shared)).toContain("3 trouvées : 2 copies de disque que Plex ne lit pas, 1 pas en français.");
  });

  it("counts what the floor refused once the other films are set aside", async () => {
    const rest = refusedFor(5, [
      { cause: "title", count: 3 },
      { cause: "resolution", count: 2 },
    ]);
    // french-ok: the sentence, refused.resolution.belowProfile_other
    expect(await textOf(rest)).toContain("2 trouvées, aucune à la résolution demandée par le profil.");
  });

  it("names each demand of the profile with its count where two share the releases found", async () => {
    const shared = refusedFor(5, [
      { cause: "language", count: 3 },
      { cause: "resolution", count: 2 },
    ]);
    // french-ok: the sentence, refused.several and its parts
    expect(await textOf(shared)).toContain("5 trouvées : 3 pas en français, 2 pas à la résolution du profil.");
  });

  it("says how many releases are above the size ceiling, with the ceiling, and offers no profile", async () => {
    const tooLarge = refusedFor(2, [], {
      searchRefusals: {
        rawCount: 2,
        causes: [{ cause: "over_size", count: 2 }],
        acceptedAudio: ["VF"],
        maxReleaseSizeDecimalGigabytes: 1.5,
      },
    });
    // french-ok: the ruled sentence, refused.over_size.aboveCeiling_other
    expect(await textOf(tooLarge)).toContain("2 releases au-dessus de la taille maximale (1,5 Go).");
    expect(await markupOf(tooLarge)).not.toContain("data-profile=");
  });

  it("says how many releases are not freeleech, and on which tracker", async () => {
    const counted = refusedFor(1, [], {
      searchRefusals: {
        rawCount: 1,
        causes: [{ cause: "not_freeleech", count: 1 }],
        acceptedAudio: ["VF"],
        freeleechOnlyTrackers: ["c411"],
      },
    });
    // french-ok: the ruled sentence, refused.not_freeleech.onTrackers_one
    expect(await textOf(counted)).toContain("1 release hors freeleech sur C411.");
    expect(await markupOf(counted)).not.toContain("data-profile=");
  });

  it("says the two cost limits together where they share every release found", async () => {
    const both = refusedFor(3, [], {
      searchRefusals: {
        rawCount: 3,
        causes: [
          { cause: "over_size", count: 2 },
          { cause: "not_freeleech", count: 1 },
        ],
        acceptedAudio: ["VF"],
        maxReleaseSizeDecimalGigabytes: 2,
        freeleechOnlyTrackers: ["c411", "v3x"],
      },
    });
    // The two ruled sentences, refused.over_size.aboveCeiling_other and refused.not_freeleech.onTrackers_one.
    const said = "2 releases au-dessus de la taille maximale (2 Go), 1 release hors freeleech sur C411, V3X."; // french-ok: the two ruled sentences
    expect(await textOf(both)).toContain(said);
  });

  it("says a cost limit and the profile together where they share the releases found", async () => {
    const shared = refusedFor(3, [], {
      searchRefusals: {
        rawCount: 3,
        causes: [
          { cause: "over_size", count: 2 },
          { cause: "language", count: 1 },
        ],
        acceptedAudio: ["VF"],
        maxReleaseSizeDecimalGigabytes: 2,
      },
    });
    // french-ok: the sentence, refused.several and its parts
    expect(await textOf(shared)).toContain("3 trouvées : 2 releases au-dessus de la taille maximale (2 Go), 1 pas en français.");
  });

  it("says today's sentence where the server names a cause this client does not know (row 970)", async () => {
    // A later server may name another cause: the client counts nothing it cannot word, and the card keeps its sentence.
    const unknown = {
      ...refusedFollow("otherFilm"),
      searchRefusals: {
        rawCount: 3,
        causes: [{ cause: "mystery" as never, count: 3 }],
        acceptedAudio: ["VF" as const],
      },
    } satisfies Follow;
    const text = await textOf(unknown);
    expect(text).toContain("Aucune release conforme au profil."); // french-ok: today's sentence, noConformRelease
    expect(text).not.toContain("trouvées"); // french-ok: the sentences it must not say
    expect(await markupOf(unknown)).not.toContain("data-profile=");
  });
});
