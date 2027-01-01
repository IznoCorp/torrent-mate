// A season whose search found nothing says so on its row (row 585, I-03).
//
// WHAT MAKES THIS NON-VACUOUS. The follow panel's row read « Demandée · attrapé » — the grab rung, in the past,
// for a season whose search had found nothing: nothing was grabbed.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import type { AcquisitionQueue } from "../../lib/queue";
import { askedSeasons } from "./asked-seasons";
import { SeasonRequested } from "./season-requested";

const TITLE = "The Dick Van Dyke Show"; // french-ok: a media title

const QUEUE = {
  inFlight: [{
    title: TITLE, kind: "show", ids: { tvdb: 41 }, season: 1, episode: null, trigger: "manual", foundNothing: true,
    ladder: ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"]
      .map((rung, index) => ({ rung, state: index < 2 ? "done" : "pending" })),
  }],
  arrivals: [],
  blocked: [],
} as unknown as AcquisitionQueue;

describe("a season whose search found nothing, on its row", () => {
  it("says the search found nothing, never a grab", () => {
    void i18next.changeLanguage("fr");
    const recovery = askedSeasons(QUEUE, { title: TITLE, kind: "show", ids: { tvdb: 41 } }).get(1);
    const html = renderToStaticMarkup(createElement(SeasonRequested, { title: TITLE, season: 1, recovery: recovery! }));
    const text = html.replace(/<[^>]*>/g, "|").replace(/\|+/g, "|");
    expect(text).toContain(`|${i18next.t("surfaces.ladder.foundNothing")}|`);
    expect(text).not.toContain(i18next.t("surfaces.ladder.rungs.grabbed"));
  });
});
