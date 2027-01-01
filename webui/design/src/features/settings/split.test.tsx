// RÉGLAGES ON A DESKTOP (choice 5A of 2027-01-01): the rubrics and the search stay beside the rubric shown, which
// the address names; the save bar sits under it.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { addressOf, destinationOf } from "../../lib/addresses";
import { SETTINGS_STATE } from "./state";
import { saveBar } from "./variants";

const held = vi.hoisted(() => ({
  beside: true, topic: "disks", verbs: new Map<string, (value: string) => void>(),
  write: vi.fn(), replace: vi.fn(), record: vi.fn(),
}));
const TOPICS = [{
  id: "disks", digests: {}, fileNames: [],
  settings: [{ key: "thresholds.min_free_space_staging_gb", file: "thresholds", type: "number", raw: 40 }],
}];
vi.mock("../../lib/beside", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/beside")>()),
  useBeside: () => held.beside, isBeside: () => held.beside,
}));
vi.mock("./queries", () => ({
  useSettings: () => ({ data: TOPICS }), useSecrets: () => ({ data: [] }),
  useConfigurationStatus: () => ({ data: undefined }),
}));
vi.mock("./banners", () => ({ SettingsBanners: () => null }));
vi.mock("../../lib/recommendation-sources", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/recommendation-sources")>()),
  useRecommendationSources: () => ({ data: [] }),
}));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: {} }) }));
vi.mock("../../lib/store-access", () => ({
  store: { touch: vi.fn(), write: held.write, read: () => ({ state: { page: "cfg" } }) },
  useStoreContent: (select: (content: unknown) => unknown) => select({ version: 0, state: { cfgTopic: held.topic } }),
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (value: string) => void) => void held.verbs.set(name, run),
}));
vi.mock("../../lib/stacked-surface", () => ({ giveTheEntryBackFirst: () => () => undefined }));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: vi.fn() }, redraw: vi.fn(), panel: { close: vi.fn(), produce: vi.fn() }, dialog: undefined,
  icons: {}, screens: {}, replaceAddress: held.replace, bridge: { record: held.record, back: vi.fn() },
}));

const { SettingsPage } = await import("./page");
await import("./topic-verb");

const drawn = (): string => renderToStaticMarkup(createElement(SettingsPage));
const row = (html: string, topic: string): string =>
  (html.match(/<button[^>]*data-part="topic"[^>]*>/g) ?? []).find((one) => one.includes(`data-topic="${topic}"`)) ?? "";

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  held.beside = true;
  held.topic = "disks";
  SETTINGS_STATE.q = "";
  vi.clearAllMocks();
  vi.stubGlobal("history", { state: { tm: "nav" } });
  vi.stubGlobal("location", { pathname: "/settings" });
  vi.stubGlobal("document", { getElementById: () => null });
});

describe("the rubrics beside the one shown", () => {
  it("keeps the search and the rubrics, marks the one shown, with no way back", () => {
    const html = drawn();
    expect(html).toContain('id="qsettings"');
    expect(row(html, "disks")).toContain('aria-current="true"');
    expect(row(html, "secrets")).not.toContain("aria-current");
    expect(html).toContain('data-setting="thresholds:thresholds.min_free_space_staging_gb"');
    expect(html).not.toContain('data-part="screen/back"');
  });

  it("shows a search's results beside the rubrics, none of them marked", () => {
    SETTINGS_STATE.q = "staging";
    const html = drawn();
    expect(html.indexOf('data-setting="')).toBeGreaterThan(html.indexOf('data-part="split/detail"'));
    expect(row(html, "disks")).not.toContain("aria-current");
  });

  it("replaces the address when another rubric is chosen, the search cleared", () => {
    SETTINGS_STATE.q = "staging";
    held.verbs.get("topic")?.("secrets");
    expect(held.write).toHaveBeenCalledWith({ cfgTopic: "secrets" });
    expect(SETTINGS_STATE.q).toBe("");
    expect(held.replace).toHaveBeenCalled();
    expect(held.record).not.toHaveBeenCalled();
  });

  it("stacks an arrival as before where the two do not stand side by side, the rubric read from its top", () => {
    held.beside = false;
    const port = { scrollTop: 480 };
    // THE LIST'S OFFSET IS KEPT FIRST: the entry is written while the port still shows it.
    held.record.mockImplementationOnce(() => expect(port.scrollTop).toBe(480));
    vi.stubGlobal("document", { getElementById: () => port });
    held.verbs.get("topic")?.("secrets");
    expect(held.record).toHaveBeenCalled();
    expect(port.scrollTop).toBe(0);
  });
});

describe("a rubric's address", () => {
  it("names the rubric and opens it", () => {
    expect(addressOf("cfg", { cfgTopic: "disks" })).toBe("/settings?rubric=disks");
    expect(destinationOf("/settings", "?rubric=disks").dials.cfgTopic).toBe("disks");
    expect(addressOf("cfg", { cfgTopic: "" })).toBe("/settings");
  });
});

describe("the save bar", () => {
  it("sits under the rubric where the two stand side by side", () => {
    expect(saveBar()).toContain("desk:[.device:has([data-split=beside])_&]:mx-0");
  });
});
