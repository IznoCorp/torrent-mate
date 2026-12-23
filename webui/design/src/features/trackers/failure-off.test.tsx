// A tracker the ENGINE switched off while its setting still reads on, as the
// server answers it (`enabled: true`, `disabled.by: failure`).
//
// The row said « on » beside « Désactivé » and drew its figures, and a tap on
// the switch filed « off » for a tracker already off. Off is what is drawn, and
// the tap asks the setting « on » again — the write the engine answers.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import "../../i18n";
import TRACKERS from "../../mocks/seeds/trackers.json";
import { SETTINGS_STATE } from "../settings/state";
import { changeSetting } from "../settings/pending-edits";
import { isOn, switchEdit } from "./activation";
import { TrackersTab } from "./trackers-tab";
import type { Tracker } from "./queries";

const SETTING = "tracker:tracker.providers.c411.enabled";

const seeded = TRACKERS[0] as unknown as Tracker;
const healthy: Tracker = { ...seeded, crossSeed: {
  enabled: false, acceptsUploads: false, engineEnabled: false, active: 0, failed: 0, lastInjectedAt: null,
} };
const failedWhileOn: Tracker = {
  ...healthy,
  enabled: true,
  disabled: { by: "failure", reason: "identifierRefused", since: 1_789_862_400 },
};

const reads = vi.hoisted(() => ({ trackers: [] as unknown[] }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useTrackers: () => ({ data: reads.trackers, isError: false }),
  useDownloads: () => ({ data: { downloads: [] } }),
  useObligations: () => ({ data: { items: [] } }),
  // THE CATALOGUE AS THE HOOK ANSWERS IT: the row reads its settings to know whether a save writes the switch.
  useSettingsCatalogue: () => ({ settings: [{ file: "tracker", key: "tracker.providers.c411.enabled", type: "boolean", raw: true }], isError: false, retry: () => undefined }),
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
// THE CATALOGUE HOLDS THE ONE SETTING, reading « on » as the server's file does.
vi.mock("../settings/queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../settings/queries")>()),
  heldSettings: () => [{ file: "tracker", key: "tracker.providers.c411.enabled", raw: true }],
}));

/** The row of one tracker, drawn. */
function row(tracker: Tracker): string {
  reads.trackers = [tracker];
  return renderToStaticMarkup(createElement(TrackersTab));
}

afterEach(() => SETTINGS_STATE.modifs.clear());

describe("a tracker switched off by a failure while its setting reads on", () => {
  it("is drawn off: its switch, its row and no figures, with why", () => {
    const html = row(failedWhileOn);
    expect(html).toContain('data-enabled="false"');
    expect(html).toContain('aria-checked="false"');
    expect(html).toContain('data-part="trackers/failure"');
    expect(html).not.toContain('data-part="trackers/volumes"');
    expect(html).not.toContain('data-part="trackers/trend"');
  });

  it("leaves a healthy tracker on, with its figures", () => {
    const html = row(healthy);
    expect(html).toContain('data-enabled="true"');
    expect(html).toContain('aria-checked="true"');
    expect(html).toContain('data-part="trackers/volumes"');
    expect(isOn(healthy)).toBe(true);
    expect(isOn(failedWhileOn)).toBe(false);
  });

  it("asks « on » again at a tap, an edit kept though the file already reads it", () => {
    const edit = switchEdit(failedWhileOn, undefined);
    expect(edit).toEqual({ value: true, kept: true });
    changeSetting(SETTING, edit.value, edit.kept);
    expect(SETTINGS_STATE.modifs.get(SETTING)).toBe(true);
  });

  it("takes the ask back at a second tap, leaving no edit", () => {
    changeSetting(SETTING, true, true);
    const edit = switchEdit(failedWhileOn, { value: true });
    changeSetting(SETTING, edit.value, edit.kept);
    expect(SETTINGS_STATE.modifs.has(SETTING)).toBe(false);
  });

  it("flips a tracker no failure holds as before", () => {
    expect(switchEdit(healthy, undefined)).toEqual({ value: false, kept: false });
    expect(switchEdit(healthy, { value: false })).toEqual({ value: true, kept: false });
  });
});
