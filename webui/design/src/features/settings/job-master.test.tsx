// A scheduled job shown « actif » under schedules stopped as a whole says it does not run.
//
// The rehearsal's screen reading (finding 10): the rubric showed each job « actif » with its hour under the master
// switch « inactif », while Système said the twelve « désactivé ». The rule is held pure, then on the rubric's rows:
// only the page can hand the rule the master the layer answered.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { MASTER_KEY, stoppedByMaster } from "./job-master";
import { SETTINGS_STATE } from "./state";
import type { Setting } from "./types";

const held = vi.hoisted(() => ({ master: false, file: "schedules" }));
const SWITCH = "schedules.jobs.search.enabled";
const OFF = "schedules.jobs.seed-purge.enabled";
const CRON = "schedules.jobs.search.cron";

/** The schedules rubric over the master as held, every setting in the held file. */
function topics() {
  const setting = (key: string, raw: unknown, type = "boolean") => ({ file: held.file, key, type, raw });
  return [{
    id: "passages", fileNames: ["schedules"], files: [],
    settings: [setting(MASTER_KEY, held.master), setting(SWITCH, true), setting(CRON, "40 3,15 * * *", "schedule"), setting(OFF, false)],
  }];
}

vi.mock("./queries", () => ({
  useSettings: () => ({ data: topics() }),
  useSecrets: () => ({ data: [] }),
  useConfigurationStatus: () => ({ data: undefined }),
}));
vi.mock("./banners", () => ({ SettingsBanners: () => null }));
// NO SOURCE REFUSES OUR KEY HERE: the page reads the sources' outcome (row 916), and these rows are not about it.
vi.mock("../../lib/recommendation-sources", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/recommendation-sources")>()),
  useRecommendationSources: () => ({ data: [] }),
}));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: {} }) }));
vi.mock("../../lib/store-access", () => ({
  store: { touch: vi.fn() },
  useStoreContent: (select: (content: unknown) => unknown) => select({ version: 0, state: { cfgTopic: "passages" } }),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: vi.fn() }, redraw: vi.fn(), panel: { close: vi.fn(), produce: vi.fn() }, dialog: undefined,
  icons: {}, bridge: {}, screens: {},
}));

/** The settings whose row says the job does not run. */
async function stoppedRows(): Promise<string[]> {
  await i18next.changeLanguage("fr");
  const { SettingsPage } = await import("./page");
  const html = renderToStaticMarkup(createElement(SettingsPage));
  return (html.match(/<button[^>]*data-part="setting\/row".*?<\/button>/g) ?? [])
    .filter((row) => row.includes('data-part="setting/stopped-by-master"')
      && row.includes(i18next.t("screens.settings.stoppedByMaster")))
    .map((row) => row.match(/data-setting="([^"]*)"/)?.[1] ?? "");
}

beforeEach(() => {
  SETTINGS_STATE.modifs.clear();
  held.master = false;
  held.file = "schedules";
});

describe("the rule", () => {
  const all = (master: unknown) => topics()[0].settings.map((one) => (one.key === MASTER_KEY ? { ...one, raw: master } : one)) as Setting[];
  const one = (key: string) => all(false).find((setting) => setting.key === key)!;

  it("holds for a job's switch shown on under a master shown off, and for nothing else", () => {
    expect(stoppedByMaster(one(SWITCH), all(false), new Map())).toBe(true);
    expect(stoppedByMaster(one(SWITCH), all(true), new Map())).toBe(false);
    expect(stoppedByMaster(one(OFF), all(false), new Map())).toBe(false);
    expect(stoppedByMaster(one(CRON), all(false), new Map())).toBe(false);
    expect(stoppedByMaster(one(MASTER_KEY), all(false), new Map())).toBe(false);
    expect(stoppedByMaster(one(SWITCH), [one(SWITCH)], new Map())).toBe(false);
  });

  it("follows the pending edits: a master about to be switched on stops nothing", () => {
    expect(stoppedByMaster(one(SWITCH), all(false), new Map([[`schedules:${MASTER_KEY}`, true]]))).toBe(false);
    expect(stoppedByMaster(one(SWITCH), all(true), new Map([[`schedules:${MASTER_KEY}`, false]]))).toBe(true);
  });
});

describe("the schedules rubric's rows", () => {
  it("say on each job shown on that it does not run, under a master off", async () => {
    expect(await stoppedRows()).toEqual([`schedules:${SWITCH}`]);
  });

  it("say nothing under a master on", async () => {
    held.master = true;
    expect(await stoppedRows()).toEqual([]);
  });

  it("say it too where the local override holds the schedules", async () => {
    held.file = "local";
    expect(await stoppedRows()).toEqual([`local:${SWITCH}`]);
  });
});
