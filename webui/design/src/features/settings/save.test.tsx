// The save of the pending edits: one write per file, `{edits, digest}` (K8-G6), a conflict kept
// beside what was written, and a refusal said on the page in words.
//
// WHAT MAKES THIS NON-VACUOUS. Two files are pending and ONE of them answers a conflict, so a save
// that cleared everything, or nothing, fails; the digest each write carries is the one pinned for
// its file, and the two differ.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { SETTINGS_STATE } from "./state";

const sent = vi.hoisted(() => [] as { path: string; body: unknown }[]);
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: (_method: string, path: string, body: unknown) => {
    sent.push({ path, body });
    return Promise.resolve({ restartRequired: true, conflict: path.endsWith("/tracker") });
  },
}));
const catalogue = vi.hoisted(() => [] as unknown[]);
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()), heldSettings: () => catalogue,
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: vi.fn() }, redraw: vi.fn(), panel: { close: vi.fn(), produce: vi.fn() }, dialog: undefined,
  icons: {}, bridge: {}, screens: {},
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ forbidden: [], holds: () => true }),
  heldRights: () => ({ forbidden: [], holds: () => true }),
}));
const shown = vi.hoisted(() => ({ page: "cfg" }));
vi.mock("../../lib/store-access", () => ({
  store: { touch: vi.fn() },
  useStoreContent: (read: (content: unknown) => unknown) => read({ version: 0, state: { page: shown.page } }),
}));

const FREE_SPACE = "thresholds:thresholds.min_free_space_staging_gb";
const SWITCH = "tracker:tracker.providers.c411.enabled";

beforeEach(() => {
  sent.length = 0;
  SETTINGS_STATE.modifs.clear();
  SETTINGS_STATE.digests.clear();
  SETTINGS_STATE.refused.clear();
  SETTINGS_STATE.conflict = false;
  SETTINGS_STATE.conflictFiles = [];
});

describe("the save bar", () => {
  it("writes each file's edits over the digest pinned for it, and keeps the conflicted file's alone", async () => {
    const { settingsVerbs } = await import("./panel-setting");
    SETTINGS_STATE.modifs.set(FREE_SPACE, 41);
    SETTINGS_STATE.modifs.set(SWITCH, false);
    SETTINGS_STATE.digests.set("thresholds", "read-thresholds");
    SETTINGS_STATE.digests.set("tracker", "read-tracker");

    await settingsVerbs.save();

    expect(sent).toEqual([
      { path: "/api/v1/config/files/thresholds", body: { edits: { "thresholds.min_free_space_staging_gb": 41 }, digest: "read-thresholds" } },
      { path: "/api/v1/config/files/tracker", body: { edits: { "tracker.providers.c411.enabled": false }, digest: "read-tracker" } },
    ]);
    expect([...SETTINGS_STATE.modifs.keys()]).toEqual([SWITCH]);
    expect(SETTINGS_STATE.conflictFiles).toEqual(["tracker"]);
  });
});

describe("one of RWK's bounds", () => {
  const CEILING = "watch_seed:rwk.disk_ceiling_gb";

  it("is written alone, and named by its label, never by its file", async () => {
    await i18next.changeLanguage("fr");
    const { toast } = await import("../../lib/shell-doors");
    const { saveSetting } = await import("./save-edits");
    catalogue.push({ file: "watch_seed", key: "rwk.disk_ceiling_gb", type: "number", raw: 100 });
    SETTINGS_STATE.modifs.set(CEILING, 120);
    SETTINGS_STATE.modifs.set("watch_seed:seed.grace", "2h");
    SETTINGS_STATE.modifs.set(FREE_SPACE, 41);
    SETTINGS_STATE.digests.set("watch_seed", "read-seed");

    await saveSetting(CEILING);
    catalogue.length = 0;

    expect(sent).toEqual([
      { path: "/api/v1/config/files/watch_seed", body: { edits: { "rwk.disk_ceiling_gb": 120 }, digest: "read-seed" } },
    ]);
    expect([...SETTINGS_STATE.modifs.keys()]).toEqual(["watch_seed:seed.grace", FREE_SPACE]);
    const said = vi.mocked(toast!.show).mock.calls.at(-1)![0].message;
    expect(said).toMatch(/^Enregistré — /); // french-ok: the rendered words
    expect(said).not.toMatch(/json5|rwk\.|watch_seed/);
  });
});

describe("the page's notices", () => {
  /** The notices' text, in French. */
  async function drawn(): Promise<string> {
    await i18next.changeLanguage("fr");
    const { SettingsBanners } = await import("./banners");
    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(SettingsBanners)));
    return html.replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'").replace(/\s+/g, " ");
  }

  it("names the file a conflict left unwritten", async () => {
    SETTINGS_STATE.conflict = true;
    SETTINGS_STATE.conflictFiles = ["tracker"];
    expect(await drawn()).toContain("tracker.json5 a changé sur le disque"); // french-ok: the rendered words
  });

  it("says the file that owes a restart by its name: the server's, never the one of an edit still waiting", async () => {
    // The edit waiting is of ANOTHER file: the notice named that one, which owes nothing before it is saved.
    SETTINGS_STATE.modifs.set("thresholds:thresholds.min_free_space_staging_gb", 41);
    const client = new QueryClient();
    client.setQueryData(["/api/v1/config/status"],
      { restartRequired: true, processes: ["web"], files: ["pipeline"], restartAvailable: true });
    await i18next.changeLanguage("fr");
    const { SettingsBanners } = await import("./banners");
    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(SettingsBanners)));
    const text = html.replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'").replace(/\s+/g, " ");
    expect(text).toContain("Les réglages de pipeline.json5 ne seront pris en compte"); // french-ok: the rendered words
    expect(text).not.toMatch(/nécessaire\. pipeline /); // french-ok: the defect's words
    expect(text).not.toContain("thresholds.json5");
    expect(html).toContain('data-restart="1"');
  });

  it("offers no restart a server cannot do, and says so in its place", async () => {
    await i18next.changeLanguage("fr");
    const { RestartBar, SettingsBanners } = await import("./banners");
    const status = { restartRequired: true, processes: ["web" as const], files: ["pipeline", "tracker"], restartAvailable: false };
    const client = new QueryClient();
    client.setQueryData(["/api/v1/config/status"], status);
    const notice = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(SettingsBanners)));
    const bar = renderToStaticMarkup(createElement(RestartBar, { status }));
    for (const drawn of [notice, bar]) {
      expect(drawn).not.toContain("data-restart");
      expect(drawn).not.toContain("<button");
      expect(drawn).toContain("pipeline.json5, tracker.json5");
    }
    expect(renderToStaticMarkup(createElement(RestartBar, { status: { ...status, restartAvailable: true } })))
      .toContain('data-restart="1"');
  });

  it("names no file over another page than the settings", async () => {
    await i18next.changeLanguage("fr");
    const { RestartBar } = await import("./banners");
    shown.page = "ratio";
    const bar = renderToStaticMarkup(createElement(RestartBar, {
      status: { restartRequired: true, processes: ["web" as const], files: ["watch_seed"], restartAvailable: true } }));
    shown.page = "cfg";
    expect(bar).toContain("Pour prendre en compte ce qui a été enregistré."); // french-ok: the rendered words
    expect(bar).not.toContain("watch_seed");
  });

  it.each(["key_refused", "circuit_open", "api_error", "no_answer", "no_credential", "no_client", "unprobeable"])(
    "says a tracker still failing (%s) with its reason in words",
    async (reason) => {
      SETTINGS_STATE.refused.set(SWITCH, {
        status: 422, detail: "This tracker still fails: it is not switched on.", code: "tracker.still_failing",
        params: { tracker: "c411", reason },
      });
      const text = await drawn();
      expect(text).toContain(i18next.t(`settings.trackerReasons.${reason}`));
      expect(text).not.toContain(reason);
      expect(text).not.toContain("This tracker still fails");
    },
  );
});

describe("a setting no save writes", () => {
  it("offers no field and says nothing of the save bar", async () => {
    await import("./panel-setting");
    const { producerFor } = await import("../../ui/panel/contract");
    const topics = [{ id: "service", fileNames: ["config"], files: [], settings: [
      { file: "config", key: "config_version", type: "number", raw: 1 }] }];
    const panel = producerFor("setting")!("config:config_version", { held: () => topics } as never)!;
    const blocks = (panel.blocs as ({ type: string; text?: unknown } | null)[]).filter((block) => block !== null);
    expect(blocks.map((block) => block.type)).not.toContain("field");
    expect(blocks.map((block) => block.text)).not.toContain(i18next.t("panels.setting.nothingWritten"));
    expect(blocks.map((block) => block.text)).toContain(i18next.t("panels.setting.notSavedHere", { file: "config.json5" }));
  });
});
