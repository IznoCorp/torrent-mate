// A tracker the engine has NO CLIENT for (a decommissioned tracker's block left in the configuration), as the
// server answers it: listed like the settings list it, off, and saying why (`disabled.by: noClient`).
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import TRACKERS from "../../mocks/seeds/trackers.json";
import { TrackersTab, noClientSentence, rosterMarks } from "./trackers-tab";
import type { Alert, Tracker } from "./queries";

const seeded = TRACKERS[0] as unknown as Tracker;
const healthy: Tracker = { ...seeded, crossSeed: {
  enabled: false, acceptsUploads: false, engineEnabled: false, active: 0, failed: 0, lastInjectedAt: null,
} };
const noClient: Tracker = { ...healthy, name: "lacale", enabled: true, disabled: { by: "noClient", reason: null, since: null } };

// THE SENTENCES, WRITTEN OUT: reading them from the catalogue would make the test agree with the code.
// french-ok: the sentence the row must show (its apostrophe hides a trailing pragma from the scan)
const WHY = "TorrentMate n'a pas de client pour ce tracker : son bloc dans la configuration ne fait rien.";
const LEGEND = "Désactivé : aucun client"; // french-ok: the legend word
const NO_ALERT: Alert = { under: new Set(), unseen: new Map() } as unknown as Alert;

const reads = vi.hoisted(() => ({ trackers: [] as unknown[] }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useTrackers: () => ({ data: reads.trackers, isError: false }),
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
  store: { touch: () => undefined },
}));

describe("a tracker the engine has no client for", () => {
  it("is drawn off with its reason, beside the trackers that have a client", () => {
    void i18next.changeLanguage("fr");
    reads.trackers = [healthy, noClient];

    const html = renderToStaticMarkup(createElement(TrackersTab)).replace(/&#x27;/g, "'");

    expect(html).toContain('data-part="trackers/no-client"');
    expect(html).toContain(WHY);
    expect(html).toContain('data-part="trackers/disabled"');
  });

  it("says why only for that reason, and wears the legend word of its own", () => {
    void i18next.changeLanguage("fr");

    expect(noClientSentence(noClient)).toBe(WHY);
    expect(noClientSentence(healthy)).toBeNull();
    expect(noClientSentence({ ...healthy, disabled: { by: "operator", reason: null, since: null } })).toBeNull();
    expect(rosterMarks(noClient, NO_ALERT).map((mark) => mark.word)).toEqual([LEGEND]);
    expect(i18next.t("screens.trackers.noClient", { lng: "en" })).toBe(
      "TorrentMate has no client for this tracker: its block in the configuration does nothing.");
  });
});
