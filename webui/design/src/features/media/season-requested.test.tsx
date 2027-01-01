// A season's row says where its recovery stands, not « Demandée » alone (row 409: The Rookie, D2).
//
// WHAT MAKES THIS NON-VACUOUS. The Rookie's eight season packs were downloaded and
// seeding, their cards « 5 sur 8 · arrivé » in « En cours », while each season's row
// on the sheet said « Demandée · auto » and nothing more. The row keeps its one chip
// (Q5, Q19) and now carries the rung the card stands on beside it. Its chip no longer says who
// launched it: an automatic recovery reads « Demandée » alone (operator, 2026-12-23, answer A of row 867).
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";
import type { AcquisitionQueue } from "../../lib/queue";
import { askedSeasons } from "./asked-seasons";
import { SeasonRequested } from "./season-requested";

const TITLE = "The Rookie : Le Flic de Los Angeles"; // french-ok: a media title
const SHOW = { title: TITLE, kind: "show", ids: { tvdb: 41 } };

/**
 * The ladder of a season's card standing on « arrived », the rungs before it passed.
 *
 * @returns The ladder.
 */
function arrivedLadder() {
  const passed = ["requested", "searched", "grabbed", "downloading"].map((rung) => ({ rung, state: "done" }));
  const ahead = ["arrived", "identified", "shelved", "verified"].map((rung) => ({ rung, state: "pending" }));
  return [...passed, ...ahead];
}

const QUEUE = {
  inFlight: [{ title: TITLE, kind: "show", ids: { tvdb: 41 }, season: 8, episode: null, trigger: "automatic", ladder: arrivedLadder() }],
  arrivals: [],
  blocked: [],
} as unknown as AcquisitionQueue;

describe("a season's recovery on its row", () => {
  it("is still asked once its folder is shared with an episode of another season", () => {
    const [asked] = QUEUE.inFlight;
    const queue = { ...QUEUE, inFlight: [], arrivals: [{ ...asked, folderHolds: ["S08E01", "S08E02", "S09E01"] }] };

    expect([...askedSeasons(queue as unknown as AcquisitionQueue, SHOW).keys()]).toEqual([8]);
  });

  it("says the rung its card stands on beside the one chip", () => {
    void i18next.changeLanguage("fr");
    const recovery = askedSeasons(QUEUE, SHOW).get(8);
    expect(recovery).toBeDefined();
    const html = renderToStaticMarkup(
      createElement(SeasonRequested, { title: TITLE, season: 8, recovery: recovery! }),
    );
    const text = html.replace(/<[^>]*>/g, "|").replace(/\|+/g, "|");
    // AN AUTOMATIC RECOVERY READS « Demandée » ALONE (operator, 2026-12-23, answer A of row 867).
    expect(text).toContain(`|${fr.screens.media.seasonRequested}|`);
    expect(text).not.toMatch(/\bauto\b/);
    expect(text).toContain(`|${fr.surfaces.ladder.copyAwaited}|`);
  });
});
