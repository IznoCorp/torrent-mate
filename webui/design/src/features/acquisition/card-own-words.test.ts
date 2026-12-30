// What a queue card says of ITS OWN request: the hold a person's pick left (the film journey), the cause its own
// search refused its releases for (row 886), the Plex check a filed film still waits on, and the arrival watch's
// two refusals of a complete download.
//
// WHAT MAKES THIS NON-VACUOUS. Each leg reads the RENDERED words against the catalogue's own. Before, a pick a
// cost limit refused said nothing on any screen; every refused request said the one sentence « aucune ne passe le
// profil »; a filed film stood on no tab; and « arrivé » waited with no reason.
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import { mediumCardMarkup, type MediumCard } from "./card-markup";

/** The words a markup draws, tags out. */
const words = (html: string): string => html.replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'").replace(/&quot;/g, '"').replace(/[ \n]+/g, " ");

/**
 * A film's card on a ladder.
 *
 * @param more What the case adds.
 * @returns The card.
 */
function card(more: Partial<QueueCard>): MediumCard {
  return {
    title: "Glass Harbour", secondaryLine: "", kind: "movie", k: "movie", ids: { tmdb: 9001 }, poster: null,
    journeyId: null, acquisitionId: 7,
    ladder: [{ rung: "requested", state: "done", at: 1 }, { rung: "searched", state: "now", at: null }],
    ...more,
  } as unknown as MediumCard;
}

describe("the card of a folder several journeys share", () => {
  it("names its own season, never its neighbour's in the same folder", () => {
    const said = words(mediumCardMarkup(card({
      title: "Silo", season: 5, episode: null, folderHolds: ["S04E01", "S05E01"], secondaryLine: undefined })));

    expect(said).toContain("S05");
    expect(said).not.toContain("S04");
  });

  it("names everything the folder holds where the card has no season of its own", () => {
    const said = words(mediumCardMarkup(card({ title: "Silo", folderHolds: ["S01E01", "S01E02"], secondaryLine: undefined })));

    expect(said).toContain("S01E01, S01E02");
  });
});

describe("a card says its own request", () => {
  it.each(["over_size", "not_freeleech", "not_better", "off_profile", "gone", "failed"] as const)("says why the release picked was not taken: %s", (pickHeld) => {
    const said = words(mediumCardMarkup(card({ pickHeld })));

    expect(said).toContain(i18next.t(`screens.acquisition.pickHeld.${pickHeld}`));
  });

  it.each([
    "fetch_failed", "client_refused", "key_refused", "already_in_client", "unverifiable", "no_seeders",
    "trackers_silent", "gone_from_client", "switched", "failed",
  ] as const)("says why it still waits after a grab: %s", (grabFailed) => {
    const sentence = i18next.t(`screens.acquisition.grabFailed.${grabFailed}`);

    expect(sentence).not.toContain("grabFailed");
    expect(words(mediumCardMarkup(card({ grabFailed })))).toContain(sentence);
  });

  it("says the VOSTFR exception asked for it alone, and nothing on a card of the common rule", () => {
    const label = i18next.t("surfaces.card.subtitlesAccepted");

    expect(words(mediumCardMarkup(card({ subtitlesAccepted: true })))).toContain(label);
    expect(words(mediumCardMarkup(card({})))).not.toContain(label);
  });

  it("never says a release a cost limit refused is gone", () => {
    const said = words(mediumCardMarkup(card({ pickHeld: "over_size" })));

    expect(said).not.toContain(i18next.t("screens.acquisition.pickHeld.gone"));
  });

  it("names the cause its own search refused its releases for (row 886)", () => {
    const refused = { rawCount: 3, causes: [{ cause: "language", count: 3 }], acceptedAudio: ["VF"] };
    const said = words(mediumCardMarkup(card({
      foundNothing: true, allFiltered: true, searchRefusals: refused,
    } as Partial<QueueCard>)));

    expect(said).toContain(i18next.t("screens.acquisition.refused.language.vf", { count: 3 }));
    expect(said).not.toContain(i18next.t("surfaces.card.searchFilteredBare"));
  });

  it("keeps the shared sentence where the search names no single cause", () => {
    const said = words(mediumCardMarkup(card({ foundNothing: true, allFiltered: true } as Partial<QueueCard>)));

    expect(said).toContain(i18next.t("surfaces.card.searchFilteredBare"));
  });

  it("says the Plex check a filed film waits on", () => {
    const said = words(mediumCardMarkup(card({
      ladder: [{ rung: "shelved", state: "done", at: 1 }, { rung: "verified", state: "waiting", at: null }],
    } as Partial<QueueCard>)));

    expect(said).toContain(i18next.t("surfaces.card.plexChecking"));
  });

  it.each(["already_taken", "superseded"])("says why a complete download will not arrive: %s", (reason) => {
    const said = words(mediumCardMarkup(card({
      ladder: [
        { rung: "downloading", state: "done", at: 1 },
        { rung: "arrived", state: "waiting", at: null, reason, resumes: "hand" },
      ],
    } as Partial<QueueCard>)));

    expect(said).toContain(i18next.t(`surfaces.ladder.reasons.${reason}`));
    expect(said).toContain(i18next.t(`surfaces.ladder.causeShort.${reason}`));
  });
});

describe("a card says what its medium lacks", () => {
  /** A reason naming one image. */
  const lack = (code: string, params: Record<string, string | number>) =>
    ({ code: `step.scrape.${code}`, params: { name: "Silo", cause: "none", ...params } }) as never;
  const FILED = [{ rung: "shelved", state: "done", at: 1 }, { rung: "verified", state: "now", at: 2 }] as never;

  it("says a filed medium is filed, then what is missing, twenty episodes in one phrase", () => {
    const episodes = Array.from({ length: 20 }, (_, index) => lack("image_missing", { part: "episode_image", season: 1, episode: index + 1 }));
    const lacks = [lack("image_missing", { part: "landscape" }), ...episodes, lack("image_stand_in", { part: "poster" })];
    const said = words(mediumCardMarkup(card({ lacks, ladder: FILED })));

    expect(said).toContain("Rangé, il manque l'image de fond et l'image de 20 épisodes."); // french-ok: the rendered words
    expect(said).toContain("Faute de mieux, une image de la vidéo remplace l'affiche."); // french-ok: the rendered words
  });

  it("does not say filed what is not yet, and names one episode or two seasons", () => {
    const lacks = [
      lack("image_missing", { part: "season_poster", season: 1 }), lack("image_missing", { part: "season_poster", season: 2 }),
      lack("episode_nfo_failed", { part: "episode_nfo", season: 2, episode: 3 }),
    ];

    expect(words(mediumCardMarkup(card({ lacks }))))
      .toContain("Il manque les affiches des saisons 1 et 2 et la fiche de l'épisode 2×3."); // french-ok: the rendered words
  });

  it("says an unplaced subtitle once, beside the image that lacks", () => {
    const remarks = [lack("subtitle_left", { files: ["Subs/eng.srt"] as never }), lack("category_defaulted", { folder: "Films" })];
    const lacks = [lack("image_missing", { part: "poster" })];
    const said = words(mediumCardMarkup(card({ remarks, lacks })));

    // french-ok: the rendered words
    for (const one of ["sous-titre", "rangé par défaut", "Il manque l'affiche."]) expect(said.split(one)).toHaveLength(2);
  });

  it("says its failure alone when it stopped, and nothing when nothing lacks", () => {
    const lacks = [lack("image_missing", { part: "poster" })];
    const word = "l'affiche"; // french-ok: the rendered words

    expect(words(mediumCardMarkup(card({ lacks, failedStep: "dispatch" })))).not.toContain(word);
    expect(words(mediumCardMarkup(card({})))).not.toContain(word);
  });
});
