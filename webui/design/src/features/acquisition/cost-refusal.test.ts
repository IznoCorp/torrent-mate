// A search a cost limit refused is said by that limit, and its door opens the limit (played on dev, 2026-12-26).
//
// WHAT MAKES THIS NON-VACUOUS. A film whose releases were all above the size ceiling read « hors profil » on its chip,
// and its door opened a quality profile that refuses none of them. The words are written out here, never read back.
import { beforeAll, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { costDoor, costDoorBesideProfile, filteredWord, refusalVerdict, refusedByProfile, waitsForAPick } from "../../lib/follow-outcome";
import { mediumCardMarkup, type MediumCard } from "./card-markup";
import { offeredActs } from "./act-rights";
import { primaryAction, secondaryActions } from "./follow-actions";
import { askLine } from "./follow-vocabulary";
import type { FollowFacts } from "./follow-facts";
import type { Follow } from "./types";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));

type Refusals = NonNullable<Follow["searchRefusals"]>;
const refusals = (causes: Record<string, number>): Refusals => ({
  rawCount: Object.values(causes).reduce((sum, count) => sum + count, 0),
  causes: Object.entries(causes).map(([cause, count]) => ({ cause, count })),
  acceptedAudio: ["VF"], maxReleaseSizeDecimalGigabytes: 15, freeleechOnlyTrackers: ["c411"],
}) as Refusals;

const CEILING = "acquire.max_film_size_gb";
const FREELEECH = "acquire.freeleech_only_trackers";

beforeAll(async () => {
  await i18next.changeLanguage("fr");
});

describe("the word of a search that kept nothing", () => {
  it.each([
    [{ over_size: 3 }, "au-dessus de 15 Go", CEILING], // french-ok: the rendered word, asserted
    [{ not_freeleech: 2 }, "hors freeleech", FREELEECH], // french-ok: the rendered word, asserted
    [{ over_size: 1, not_freeleech: 4 }, "hors freeleech", FREELEECH], // french-ok: the rendered word, asserted
    [{ title: 6, over_size: 1 }, "au-dessus de 15 Go", CEILING], // french-ok: the rendered word, asserted
  ])("%j is worded by its limit, and opens it", (causes, word, setting) => {
    expect(filteredWord(refusals(causes), i18next.t)).toBe(word);
    expect(costDoor(refusals(causes), i18next.t)?.setting).toBe(setting);
  });

  it.each([
    ["fr", 15, "au-dessus de 15 Go"], // french-ok: the rendered word, asserted
    ["fr", 1.5, "au-dessus de 1,5 Go"], // french-ok: the rendered word, asserted
    ["en", 1.5, "above 1.5 GB"],
  ])("tells the ceiling as it was set, in %s: %d", async (language, ceiling, word) => {
    await i18next.changeLanguage(language);
    try {
      expect(filteredWord({ ...refusals({ over_size: 2 }), maxReleaseSizeDecimalGigabytes: ceiling }, i18next.t)).toBe(word);
    } finally {
      await i18next.changeLanguage("fr");
    }
  });

  it.each([
    ["episode", { maxReleaseSizeFor: "episode" }, "d'un épisode", "acquire.max_episode_size_gb"], // french-ok: the rendered word, asserted
    ["movie", { maxReleaseSizeFor: "movie" }, "d'un film", CEILING], // french-ok: the rendered word, asserted
    ["season", { maxReleaseSizeFor: "season" }, "d'une saison", "acquire.max_season_size_gb"], // french-ok: the rendered word, asserted
    ["episode of a former search", { season: 1, episode: 2 }, "d'un épisode", "acquire.max_episode_size_gb"], // french-ok: the rendered word, asserted
  ])("names the ceiling of what was asked, and opens that one: %s", (_asked, told, word, setting) => {
    const held = { ...refusals({ over_size: 2 }), ...told } as Refusals;
    expect(refusalVerdict(held, i18next.t)).toContain(word);
    expect(costDoor(held, i18next.t)).toMatchObject({ setting, label: expect.stringContaining(word) });
  });

  it.each([
    [{ over_size: 2, language: 1 }, "hors profil et au-dessus de 15 Go", CEILING], // french-ok: the rendered word, asserted
    [{ not_freeleech: 1, resolution: 4 }, "hors profil et hors freeleech", FREELEECH], // french-ok: the rendered word, asserted
    [{ over_size: 1, not_freeleech: 2, stereo_3d: 1 }, "hors profil et hors freeleech", FREELEECH], // french-ok: the rendered word, asserted
  ])("%j is worded by both, and the limit's door stands beside the profile's", (causes, word, setting) => {
    expect(filteredWord(refusals(causes), i18next.t)).toBe(word);
    expect(costDoor(refusals(causes), i18next.t)).toBeNull();
    expect(costDoorBesideProfile(refusals(causes), i18next.t)?.setting).toBe(setting);
  });

  it.each([[{ held_copy: 1 }], [{ not_better: 2, language: 1 }]])(
    "%j is no matter of the profile: nothing better than the copy in place", (causes) => {
      expect(filteredWord(refusals(causes), i18next.t)).toBe("rien de mieux"); // french-ok: the rendered word, asserted
    });

  it.each([
    [{ language: 3 }, "aucune en français"], // french-ok: the rendered word, asserted
    // The profile refused none of these: their sentence never named it.
    [{ over_size: 2, seeders: 1 }, "rien qui corresponde"], // french-ok: the rendered word, asserted
    [{ title: 3 }, "rien qui corresponde"], // french-ok: the rendered word, asserted
  ])(
    "%j names no limit: none accounts for it alone", (causes, word) => {
      expect(filteredWord(refusals(causes), i18next.t)).toBe(word);
      expect(costDoor(refusals(causes), i18next.t)).toBeNull();
      expect(costDoorBesideProfile(refusals(causes), i18next.t)).toBeNull();
    });

  it("is the same on the queue's chip and in the follow's counted line", () => {
    const card = {
      title: "LOLA", ladder: ["requested", "searched", "grabbed"].map((rung, at) => ({ rung, state: at < 2 ? "done" : "pending" })),
      foundNothing: true, allFiltered: true, searchRefusals: refusals({ over_size: 3 }),
    } as unknown as MediumCard;
    const chip = /data-part="chip"[^>]*>([^<]*)</.exec(mediumCardMarkup(card))?.[1];
    expect(chip).toBe("au-dessus de 15 Go"); // french-ok: the rendered word, asserted
    const counts = { foundNothing: 0, allFiltered: 1, inconclusive: 0, notSearched: 0 };
    expect(askLine(counts, refusals({ over_size: 3 }))).toContain("au-dessus de 15 Go"); // french-ok: the rendered word, asserted
  });
});

describe("a replacement's search that found the copy in place beside releases it refused", () => {
  // The copy alone was said, and the dead swarm or the ceiling beside it was hidden.
  it.each([
    // french-ok: the rendered sentence, asserted
    [{ seeders: 1, held_copy: 1 }, "La version déjà en place, et à côté\u00a0: 1 trouvée, sans assez de sources"],
    // french-ok: the rendered sentence, asserted
    [{ over_size: 1, held_copy: 1 }, "La version déjà en place, et à côté\u00a0: 1 release au-dessus de la taille maximale (15 Go)"],
    // french-ok: the rendered sentence, asserted
    [{ language: 2, title: 3, held_copy: 1 }, "La version déjà en place, et à côté\u00a0: 2 trouvées, aucune en français"],
    // french-ok: the rendered sentence, asserted
    [{ seeders: 1, over_size: 1, held_copy: 1 }, "La version déjà en place, et à côté\u00a0: 1 sans assez de sources, 1 release au-dessus de la taille maximale (15 Go)"],
    // french-ok: the rendered sentence, asserted
    [{ title: 3, held_copy: 1 }, "1 conforme au profil\u00a0: c'est la version déjà en place"],
  ])("%j says both", (causes, sentence) => {
    expect(refusalVerdict(refusals(causes as Record<string, number>), i18next.t)).toBe(sentence);
  });

  it("opens the way out of the other cause", () => {
    expect(costDoor(refusals({ over_size: 1, held_copy: 1 }), i18next.t)?.setting).toBe(CEILING);
    // french-ok: the rendered word, asserted
    expect(filteredWord(refusals({ over_size: 1, held_copy: 1 }), i18next.t)).toBe("au-dessus de 15 Go");
    expect(refusedByProfile({ searchRefusals: refusals({ language: 1, held_copy: 1 }) })).toBe(true);
    expect(costDoor(refusals({ held_copy: 1 }), i18next.t)).toBeNull();
  });
});

describe("a search whose releases are kept for a person's pick", () => {
  it("says so before what the profile refused beside them, and leads to no setting", () => {
    const kept = refusals({ language: 3, year: 2 });
    expect(refusalVerdict(kept, i18next.t)).toBe(i18next.t("screens.acquisition.refused.year.notStated", { count: 2 }));
    expect(filteredWord(kept, i18next.t)).toBe(i18next.t("surfaces.ladder.yearUnsaid"));
    expect(waitsForAPick(kept)).toBe(true);
    expect(costDoor(kept, i18next.t)).toBeNull();
    expect(waitsForAPick(refusals({ language: 3 }))).toBe(false);
  });
});

describe("the follow panel of a film a cost limit refused", () => {
  const facts = (toProfile: boolean) => ({
    follow: { title: "LOLA", kind: "movie", status: "pending" }, isFilm: true, isFollowed: true, incomplete: false,
    toTake: false, toResolve: toProfile, toProfile, costDoor: { label: "Raise it", setting: CEILING }, plexMatch: false,
    plexNotFound: false, tunnelError: false, closure: null, setAside: false, hasSheet: true, resolveMedium: null,
    errorMedium: null, setAsideMedium: null, inLibrary: false, followOffer: null, followKey: "tmdb:19",
  }) as unknown as FollowFacts;
  const doors = (held: FollowFacts) => [primaryAction(held), ...secondaryActions(held)]
    .filter((one) => one?.target?.["open-setting"] !== undefined);

  it("opens the limit's setting, once, whether it leads or stands beside the search", () => {
    expect(primaryAction(facts(true))?.target).toEqual({ "open-setting": CEILING });
    expect(doors(facts(true))).toHaveLength(1);
    expect(doors(facts(false))).toHaveLength(1);
  });

  it("stands beside the profile's where the two refused the releases between them", () => {
    const both = { ...facts(true), costDoor: null, costDoorBeside: { label: "Raise it", setting: CEILING } } as FollowFacts;
    expect(primaryAction(both)?.target).toEqual({ profile: "LOLA", "follow-key": "tmdb:19" });
    expect(doors(both)).toHaveLength(1);
  });

  it("is offered to whoever may read the settings, and to nobody else", () => {
    const door = [{ text: "Raise it", target: { "open-setting": CEILING } }];
    const rights = (held: boolean) => ({ known: true, id: "a", forbidden: [], holds: () => held, holdsAny: () => held }) as never;
    expect(offeredActs(door as never, {} as never, rights(true))).toHaveLength(1);
    expect(offeredActs(door as never, {} as never, rights(false))).toHaveLength(0);
  });
});
