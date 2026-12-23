// A tracker's account volumes, written as the tracker's own site writes them.
//
// Counted in thousands, the row and the panel read « 549,8 Go » and « 1 649,3 Go »
// where a tracker's site shows « 512 » and « 1,500 »: the trackers count in 1024s, and the
// unit says so — « Gio » and « Tio », never the decimal « Go » and « To » of every other screen.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import "../../i18n";
import TRACKERS from "../../mocks/seeds/trackers.json";
import { producerFor, type PanelCache } from "../../ui/panel/contract";
import { TrackersTab } from "./trackers-tab";
import "./panel-tracker";
import type { Tracker } from "./queries";

const seeded = TRACKERS[0] as unknown as Tracker;
const tracker: Tracker = {
  ...seeded,
  crossSeed: { enabled: false, acceptsUploads: false, engineEnabled: false, active: 0, failed: 0, lastInjectedAt: null },
  figures: { ...seeded.figures!, downloadedBytes: 549_755_813_888, uploadedBytes: 1_649_267_441_664 },
};
const SAID = "Téléchargé 512 Gio · Envoyé 1,500 Tio"; // french-ok: the rendered line

vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useTrackers: () => ({ data: [tracker], isError: false }),
  useDownloads: () => ({ data: { downloads: [] } }),
  useObligations: () => ({ data: { items: [] } }),
  // THE CATALOGUE AS THE HOOK ANSWERS IT: the row reads its settings to know whether a save writes the switch.
  useSettingsCatalogue: () => ({ settings: [], isError: false, retry: () => undefined }),
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ holds: () => true }),
}));
vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  useStoreContent: () => 0,
  store: { touch: () => undefined },
}));

describe("a tracker's account volumes", () => {
  it("are counted in 1024s on its row and on its panel", () => {
    expect(renderToStaticMarkup(createElement(TrackersTab))).toContain(SAID);
    // The roster holds the one tracker; the settings catalogue answers empty.
    const cache = { held: (key: unknown) => (String(key).includes("config") ? [] : [tracker]) } as PanelCache;
    expect(JSON.stringify(producerFor("tracker")?.(tracker.name, cache))).toContain(SAID);
  });
});
