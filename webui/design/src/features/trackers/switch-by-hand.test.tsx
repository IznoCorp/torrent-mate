// A tracker's switch files the edit Réglages files — under the file the CATALOGUE serves the setting in.
//
// On an environment whose `local.json5` holds the trackers, the catalogue serves
// `tracker.providers.<name>.enabled` under the file `local`, which no save writes. The row filed its edit under
// `tracker:…` whatever the catalogue said: the setting did not exist, the edit was dropped without a word, and the
// switch answered nothing (the rehearsal's screen reading, finding 6). A control is absent or it acts: the row
// offers no switch there, and says where the activation is set.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "i18next";
import "../../i18n";
import TRACKERS from "../../mocks/seeds/trackers.json";
import { activationSetting, switchEdit } from "./activation";
import { TrackersTab } from "./trackers-tab";
import type { Setting, Tracker } from "./queries";

// The seed's row, with the cross-seed summary the server always answers.
const seeded: Tracker = { ...(TRACKERS[0] as unknown as Tracker), crossSeed: {
  enabled: false, acceptsUploads: false, engineEnabled: false, active: 0, failed: 0, lastInjectedAt: null,
} };
const KEY = `tracker.providers.${seeded.name}.enabled`;
const inTrackerFile = [{ file: "tracker", key: KEY, type: "boolean", raw: true }] as Setting[];
const inLocalOverride = [{ file: "local", key: KEY, type: "boolean", raw: true }] as Setting[];

const reads = vi.hoisted(() => ({ settings: undefined as unknown, control: true }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useTrackers: () => ({ data: [seeded], isError: false }),
  useDownloads: () => ({ data: { downloads: [] } }),
  useObligations: () => ({ data: { items: [] } }),
  useSettingsCatalogue: () => ({ settings: reads.settings, isError: false, retry: () => undefined }),
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ holds: () => reads.control }),
}));
vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  useStoreContent: () => 0,
}));

/** The roster drawn over one catalogue, by an account holding the control right or not. */
function roster(settings: Setting[] | undefined, control = true): string {
  reads.settings = settings;
  reads.control = control;
  return renderToStaticMarkup(createElement(TrackersTab));
}

describe("a tracker's activation switch, by the file that holds its setting", () => {
  it("files under the catalogue's own file", () => {
    expect(activationSetting(seeded.name, inTrackerFile)).toBe(`tracker:${KEY}`);
  });

  it("has no identity to file under where the local override holds the setting, nor while the catalogue is unread", () => {
    expect(activationSetting(seeded.name, inLocalOverride)).toBeNull();
    expect(activationSetting(seeded.name, undefined)).toBeNull();
    expect(activationSetting(seeded.name, [])).toBeNull();
  });

  it("draws the switch where a save writes the setting, and no by-hand line", () => {
    const html = roster(inTrackerFile);
    expect(html).toContain('data-part="trackers/switch"');
    expect(html).not.toContain('data-part="trackers/by-hand"');
  });

  it("draws no switch where the local override holds it, and says where it is set", () => {
    const html = roster(inLocalOverride);
    expect(html).not.toContain('data-part="trackers/switch"');
    expect(html).toContain('data-part="trackers/by-hand"');
    expect(html).toContain(i18next.t("screens.trackers.byHand", { file: "local.json5" }));
    // The row still says its state.
    expect(html).toContain('data-part="trackers/entry"');
  });

  // PLAYED ON DEV, 2026-12-26: « off » saved, the switch went back to « on » — the running value — and a tap on it
  // filed « off », which the file already held, so nothing could be saved nor undone from the page.
  it("shows the value saved while the server runs the other one, says it waits for the restart, and undoes it", () => {
    const [setting] = inTrackerFile;
    const savedOff: Setting[] = [{ ...setting, raw: false } as Setting];
    const running = { ...seeded, enabled: true, disabled: null } as Tracker;

    const html = roster(savedOff);
    expect(html).toMatch(/aria-checked="false"[^>]*data-part="trackers\/switch"|data-part="trackers\/switch"[^>]*aria-checked="false"/);
    expect(html).toContain(i18next.t("screens.trackers.savedOff"));
    expect(i18next.t("screens.trackers.savedOff")).toContain("prendra effet au redémarrage"); // french-ok: the operator's words
    expect(switchEdit(running, undefined, savedOff[0])).toEqual({ value: true, kept: false });
    expect(switchEdit(running, { value: true }, savedOff[0])).toEqual({ value: false, kept: false });
  });

  it("says nothing of a restart when the server runs what the file holds", () => {
    expect(roster(inTrackerFile)).not.toContain('data-part="trackers/awaits-restart"');
  });

  it("draws no switch while the catalogue is unread", () => {
    expect(roster(undefined)).not.toContain('data-part="trackers/switch"');
  });

  it("says nothing of the file to an account that could not move the switch anyway", () => {
    expect(roster(inLocalOverride, false)).not.toContain('data-part="trackers/by-hand"');
  });
});
