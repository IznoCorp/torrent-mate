// What the Trackers screens said on the preprod at phone width that was not true (reading of 2026-12-26).
//
// WHAT MAKES THIS NON-VACUOUS. Each surface is built as the page builds it (the panel's facts, the card's
// deadline, the roster and the cross-seed block rendered) and read:
//  - « Ratio sur ce tracker » named the torrent's OWN ratio, which reads as the account's, and the sweep's
//    reading said the same figure again a few lines below;
//  - a deadline falling today was written with its day alone, so nothing said at what hour it ends;
//  - a tracker the engine has no client for kept its three switches, beside a sentence saying its block does
//    nothing: a tap wrote a setting that changes nothing;
//  - the tracker panel's guidance said a torrent is free AT the floor, where the server frees it at the floor
//    plus a margin, or by seed time, whichever comes first.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import TRACKERS from "../../mocks/seeds/trackers.json";
import "../../ui/panel";
import { rendererFor } from "../../ui/panel/contract";
import { factsOf } from "./panel-torrent";
import { policyNote } from "./panel-tracker";
import "./panel-cross-seed";
import type { Download, Tracker } from "./queries";
import { deadlineOf } from "./torrent-card";
import { TrackersTab } from "./trackers-tab";

const reads = vi.hoisted(() => ({ trackers: [] as unknown[] }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useTrackers: () => ({ data: reads.trackers, isError: false }),
  useDownloads: () => ({ data: { downloads: [] } }),
  useObligations: () => ({ data: { items: [] } }),
  // BOTH ACTIVATIONS ARE SAVED BY THE TRACKER FILE, so each row's switch would file a real edit.
  useSettingsCatalogue: () => ({
    settings: ["rivertrack", "quietshelf"].map((name) => (
      { file: "tracker", key: `tracker.providers.${name}.enabled`, type: "boolean", raw: true }
    )),
    isError: false,
    retry: () => undefined,
  }),
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ holds: () => true }),
  heldRights: () => ({ holds: () => true }),
}));
vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  useStoreContent: () => 0,
  store: { touch: () => undefined },
}));

// AN INVENTED ENTRY AND TRACKER: no real title, tracker nor figure.
const [seededEntry] = DOWNLOADS as unknown as Download[];
const entry: Download = {
  ...seededEntry, name: "Harbor.Lights.S01E03.1080p.WEB", title: "Harbor Lights", tracker: "rivertrack",
  ids: null, poster: null, crossSeed: null, deadline: null, rulesTracker: null, ratio: 0.84,
};
const owed = {
  infoHash: "h", sourceTracker: "rivertrack", title: null, dispatchedPath: null,
  minimumRatio: 1, requiredRatio: 1.1, minimumSeedTimeSeconds: 72 * 3600,
  observedRatio: 0.84, accumulatedSeedTimeSeconds: 31 * 3600, hitAndRunCount: null,
  addedAt: 1790812800, satisfiedAt: null, satisfiedBy: null, breachedAt: null, releasedAt: null,
  releasedBy: null, crossSeedOf: null, seedRule: "time_or_ratio", ruleShown: "same",
  writtenRule: { seedRule: "time_or_ratio", minimumRatio: 1, minimumSeedTimeSeconds: 72 * 3600 },
  todayRule: { seedRule: "time_or_ratio", minimumRatio: 1, minimumSeedTimeSeconds: 72 * 3600 }, metEarlierAt: null,
} as NonNullable<Parameters<typeof factsOf>[1]>;
const seededTracker = TRACKERS[0] as unknown as Tracker;
const healthy: Tracker = { ...seededTracker, name: "rivertrack", disabled: null, crossSeed: {
  enabled: false, acceptsUploads: false, engineEnabled: true, active: 0, failed: 0, lastInjectedAt: null,
} };
const noClient: Tracker = { ...healthy, name: "quietshelf", enabled: true, disabled: { by: "noClient", reason: null, since: null } };

/** A sentence of the torrent panel. */
const panelWord = (key: string, values: Record<string, unknown> = {}): string =>
  i18next.t(`screens.torrents.panel.${key}`, values);

describe("the torrent panel's ratio", () => {
  it("is named the torrent's, never « on this tracker », whether a tracker is known or not", async () => {
    await i18next.changeLanguage("fr");
    for (const one of [entry, { ...entry, tracker: null }]) {
      const line = factsOf(one, undefined).find((fact) => fact.v === "0,84");
      expect(line?.c).toBe(panelWord("ratio"));
      expect(line?.c).not.toMatch(/tracker/i);
    }
  });

  it("is said once: the sweep's reading does not repeat the same figure", () => {
    const reading = factsOf(entry, owed).find((fact) => fact.c === panelWord("observed"))?.v;
    expect(reading).toBe(panelWord("observedSeedTime", { hours: "31" }));
  });

  it("keeps the sweep's ratio where it differs from the client's", () => {
    const reading = factsOf({ ...entry, ratio: 0.91 }, owed).find((fact) => fact.c === panelWord("observed"))?.v;
    expect(reading).toContain(panelWord("observedRatio", { ratio: "0,84" }));
  });
});

describe("a dated deadline", () => {
  const NOW = new Date(2031, 4, 10, 9, 0, 0);
  const at = (date: Date): number => Math.floor(date.getTime() / 1000);

  it("says its hour when it falls within two days", () => {
    const today = { ...entry, deadlineState: "dated", deadline: at(new Date(2031, 4, 10, 21, 30, 0)) } as Download;
    const said = deadlineOf(today, NOW)?.date;
    expect(said).toContain(i18next.t("surfaces.clock.timeOfDay", { hour: "21", minute: "30" }));
  });

  it("says its day alone beyond", () => {
    const later = { ...entry, deadlineState: "dated", deadline: at(new Date(2031, 4, 20, 21, 30, 0)) } as Download;
    const said = deadlineOf(later, NOW)?.date;
    expect(said).not.toContain(i18next.t("surfaces.clock.timeOfDay", { hour: "21", minute: "30" }));
  });
});

describe("a tracker the engine has no client for", () => {
  it("draws no activation switch on its row, the others keep theirs", () => {
    reads.trackers = [healthy, noClient];
    const html = renderToStaticMarkup(createElement(TrackersTab));
    expect(html).toContain('data-tracker-switch="rivertrack"');
    expect(html).not.toContain('data-tracker-switch="quietshelf"');
  });

  it("draws neither its cross-seed nor its uploads switch in its panel", () => {
    reads.trackers = [healthy, noClient];
    const block = (tracker: Tracker) => renderToStaticMarkup(createElement(() => rendererFor("crossSeedSwitch")!({
      type: "crossSeedSwitch", tracker: tracker.name, summary: tracker.crossSeed, switched: null,
    })));
    expect(block(healthy)).toContain('data-part="tracker/cross-seed-switch"');
    expect(block(healthy)).toContain('data-part="tracker/uploads-switch"');
    expect(block(noClient)).toContain('data-part="tracker/cross-seed-state"');
    expect(block(noClient)).not.toContain('data-part="tracker/cross-seed-switch"');
    expect(block(noClient)).not.toContain('data-part="tracker/uploads-switch"');
  });
});

describe("the tracker panel's guidance under a ratio floor", () => {
  // THE WORDS, WRITTEN OUT: reading them from the catalogue would make the test agree with the code.
  const MARGIN = "marge"; // french-ok: the margin the server adds to the floor, which the sentence must name
  const SEED_TIME = "durée de partage"; // french-ok: the other arm that frees a torrent
  const AT_THE_FLOOR = "à partir duquel un torrent peut être retiré"; // french-ok: the sentence that was false by the margin

  it("says a torrent is freed by its seed time or above the floor by a margin, never at the floor", async () => {
    await i18next.changeLanguage("fr");
    // THE FIGURE, where the server names it (preprod reading, 2026-12-25: « d'une marge », with no figure).
    expect(policyNote([], 2, false, 1.1)).toContain("1,10");
    const said = policyNote([], 2, false);
    expect(said).toContain(MARGIN);
    expect(said).toContain(SEED_TIME);
    expect(said).not.toContain(AT_THE_FLOOR);
  });
});

describe("a tracker's cross-seed switched off", () => {
  // Read again after its running ones were stopped: nothing of this visit says so, the count does.
  const detail = (active: number) => {
    reads.trackers = [{ ...healthy, crossSeed: { ...healthy.crossSeed, active } }];
    return renderToStaticMarkup(createElement(() => rendererFor("crossSeedSwitch")!({
      type: "crossSeedSwitch", tracker: "rivertrack", summary: (reads.trackers[0] as Tracker).crossSeed, switched: null,
    })));
  };

  it("says none is in progress when none is", async () => {
    await i18next.changeLanguage("en");
    expect(detail(0)).toContain("and none is in progress");
    expect(detail(0)).not.toContain("continue until");
  });

  it("says those in progress continue when some are", async () => {
    await i18next.changeLanguage("en");
    expect(detail(2)).toContain("continue until they are stopped");
  });
});
