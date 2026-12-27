// A film whose release was another film's says what was downloaded, on its card, its panels and its sheet.
//
// « Avatar 5 » (announced for 2031) had taken « Avatar » of 2009, and every screen said « Avatar 5 · Téléchargé ».
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import { acquisitionStanding } from "../../lib/film-request";
import type { QueueCard } from "../../lib/engine-queue";
import { mediumCardMarkup, type MediumCard } from "./card-markup";

const CARD = {
  title: "Avatar 5", kind: "movie", ids: { tmdb: 393209 }, journeyId: "j1", acquisitionId: "1", mediaId: null, poster: null,
  takenInstead: "Avatar (2009)", releaseDate: undefined,
  ladder: [{ rung: "requested", state: "done", at: 1 }, { rung: "searched", state: "done", at: 1 },
    { rung: "grabbed", state: "done", at: 1 }, { rung: "downloading", state: "now", at: 1 }],
};

describe("a film another film was taken for", () => {
  it("says on its card what was downloaded", () => {
    expect(mediumCardMarkup(CARD as unknown as MediumCard))
      .toContain(i18next.t("surfaces.card.takenInstead", { taken: "Avatar (2009)" }));
  });

  it("is not said on its way by its sheet", () => {
    expect(acquisitionStanding(CARD as unknown as QueueCard)).toMatchObject({
      label: i18next.t("screens.media.acquisitionTakenInstead", { taken: "Avatar (2009)" }), moving: false,
    });
  });
});
