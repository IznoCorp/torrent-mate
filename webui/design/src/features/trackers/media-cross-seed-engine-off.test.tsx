// The media sheet's cross-seed block says the engine is off whenever it has a torrent to speak of
// (journeys 2026-12-25).
//
// WHAT MAKES THIS NON-VACUOUS. The sentence was drawn only over a pair « pas encore cherché »: with no
// pair at all the sheet said « Aucun autre tracker n'est éligible » alone, while the torrent's panel said
// the engine was off over the same torrent. The block is rendered over the two reads it makes — the
// medium's torrents and the trackers' roster — answered apart, by their keys.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { MediaCrossSeed } from "./media-cross-seed";
import { TRACKERS_KEY } from "../../lib/query-keys";

const held = vi.hoisted(() => ({ torrents: [] as unknown[], engineEnabled: false, sees: true }));

vi.mock("@tanstack/react-query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-query")>()),
  useQuery: ({ queryKey }: { queryKey: readonly unknown[] }) => ({
    data: queryKey[0] === TRACKERS_KEY[0]
      ? [{ name: "c411", crossSeed: { engineEnabled: held.engineEnabled } }]
      : { torrents: held.torrents, clientOff: false },
    error: null,
    isError: false,
  }),
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ holds: () => held.sees }),
}));

const ALONE = { infoHash: "a".repeat(40), name: "Film", tracker: "c411", pairs: [], titleExcluded: false };

// THE SENTENCE, WRITTEN OUT: reading it from the catalogue would make the test agree with the code.
const ENGINE_OFF = "Le cross-seed est coupé"; // french-ok: the engine-off sentence's first words

/**
 * The block's markup, in French.
 *
 * @returns The markup.
 */
function sheet(): string {
  void i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(MediaCrossSeed, { provider: "tmdb", identifier: "603" }))
    .replace(/&#x27;/g, "'");
}

describe("the sheet's cross-seed block while the engine is off", () => {
  it("says so over a torrent with no pair, as the torrent's panel does", () => {
    Object.assign(held, { torrents: [ALONE], engineEnabled: false });

    const html = sheet();

    expect(html).toContain('data-part="media/cross-seed-engine-off"');
    expect(html).toContain(ENGINE_OFF);
  });

  it("says nothing of the engine while it is on", () => {
    Object.assign(held, { torrents: [ALONE], engineEnabled: true });

    expect(sheet()).not.toContain("media/cross-seed-engine-off");
  });

  // THE NAME RÉGLAGES WRITES, the key staying the row's address (played on dev, 2026-12-26: « lacale »).
  it("calls each tracker what the Trackers page calls it", () => {
    Object.assign(held, { torrents: [{ ...ALONE, tracker: "c411", pairs: [
      { tracker: "lacale", state: "notSearched", reason: null, waitReason: null },
    ] }], engineEnabled: true });

    const html = sheet();

    expect(html).toContain(">LaCale<");
    expect(html).toContain("C411");
    expect(html).toContain('data-tracker="lacale"');
  });

  it("draws nothing at all for an account that does not see the trackers, whatever the cache holds", () => {
    Object.assign(held, { torrents: [ALONE], engineEnabled: false, sees: false });
    const html = sheet();
    held.sees = true;

    expect(html).toBe("");
  });

  it("draws no block for a medium no torrent carries, whatever the engine", () => {
    Object.assign(held, { torrents: [], engineEnabled: false });

    expect(sheet()).toBe("");
  });
});
