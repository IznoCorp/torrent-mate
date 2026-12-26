// A tracker is called on the Trackers screen what Réglages calls it (preprod reading of 2026-12-26).
//
// The roster and the panel drew the configuration key as served (« c411 », « lacale ») where Réglages writes the
// curated subject (« C411 », « LaCale »).
//
// WHAT MAKES THIS NON-VACUOUS. The roster is rendered and the panel produced over a tracker whose key and name
// differ: the drawn name is read from the markup and from the panel's title.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import "../../i18n";
import TRACKERS from "../../mocks/seeds/trackers.json";
import { trackerName } from "../../lib/tracker-name";
import { TrackersTab } from "./trackers-tab";
import type { Tracker } from "./queries";

const seeded: Tracker = { ...(TRACKERS[0] as unknown as Tracker), name: "lacale", crossSeed: {
  enabled: false, acceptsUploads: false, engineEnabled: false, active: 0, failed: 0, lastInjectedAt: null,
} };

vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useTrackers: () => ({ data: [seeded], isError: false }),
  useDownloads: () => ({ data: { downloads: [] } }),
  useObligations: () => ({ data: { items: [] } }),
  useSettingsCatalogue: () => ({ settings: [], isError: false, retry: () => undefined }),
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ holds: () => true }),
}));
vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  useStoreContent: () => 0,
}));

describe("a tracker's name on the Trackers screen", () => {
  it("is the settings' subject, the key staying the row's address", () => {
    expect(trackerName("lacale")).toBe("LaCale");
    const html = renderToStaticMarkup(createElement(TrackersTab));
    expect(html).toMatch(/data-part="trackers\/name"[^>]*>LaCale</);
    expect(html).toContain('data-tracker="lacale"');
    expect(html).toContain('data-tracker-open="lacale"');
  });
});
