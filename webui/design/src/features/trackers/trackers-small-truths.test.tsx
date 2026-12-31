// Two sentences of the Trackers screens that contradicted their neighbours.
//
// WHAT MAKES THIS NON-VACUOUS. A tracker disabled for lack of a client read « Désactivé par vous » in the
// filter sheet, against « Désactivé : aucun client » on its own panel: the sheet knew two causes of three.
// The media sheet's cross-seed block listed « pas encore cherché » pairs with the engine switched off and
// did not say so, which the torrent's panel does: a search that will not come read as one that is late.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";
import { MediaCrossSeed } from "./media-cross-seed";
import { offWord } from "./panel-selector";
import { type Tracker } from "./queries";
import { TRACKERS_KEY } from "../../lib/query-keys";

const held = vi.hoisted(() => ({ engineEnabled: true }));

const PAIRS = {
  clientOff: false,
  torrents: [{
    infoHash: "a".repeat(40), name: "Film.2024.1080p", tracker: "c411", titleExcluded: false,
    pairs: [{ tracker: "v3x", state: "notSearched", reason: null, waitReason: null }],
  }],
};

vi.mock("@tanstack/react-query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-query")>()),
  useQuery: (options: { queryKey: readonly unknown[] }) =>
    JSON.stringify(options.queryKey) === JSON.stringify(TRACKERS_KEY)
      ? { data: [{ name: "c411", crossSeed: { engineEnabled: held.engineEnabled } }], error: null }
      : { data: PAIRS, error: null },
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ holds: () => true }),
}));

/** The media sheet's cross-seed block, French. */
function block(): string {
  void i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(MediaCrossSeed, { provider: "tmdb", identifier: "603" }))
    .replace(/&#x27;/g, "'");
}

/** A tracker switched off for this cause. */
const off = (by: string, reason: string | null = null): Tracker =>
  ({ name: "c411", disabled: { by, reason } }) as unknown as Tracker;

describe("the filter sheet's word for a tracker switched off", () => {
  it("says a tracker with no client is off for lack of one, never « par vous »", () => {
    void i18next.changeLanguage("fr");
    expect(offWord(off("noClient"))).toBe(fr.screens.trackers.legendNoClient);
  });

  it("keeps « par vous » for the operator's own switch", () => {
    void i18next.changeLanguage("fr");
    expect(offWord(off("operator"))).toBe(fr.screens.trackers.legendOperator);
  });
});

describe("the media sheet's cross-seed block with the engine off", () => {
  it("says the engine is off over pairs not searched yet", () => {
    held.engineEnabled = false;
    const html = block();
    expect(html).toContain('data-part="media/cross-seed-engine-off"');
    expect(html).toContain(fr.screens.crossSeed.switch.engineOff);
  });

  it("says nothing of the engine while it runs", () => {
    held.engineEnabled = true;
    expect(block()).not.toContain('data-part="media/cross-seed-engine-off"');
  });
});
