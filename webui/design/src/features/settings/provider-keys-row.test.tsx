// The rubric's rows over a provider enabled without its key: the row says it cannot run, and which key it lacks.
//
// WHAT THIS HOLDS THAT `provider-keys.test.ts` CANNOT: the wiring. The rule is pure; only the page can hand it the
// secrets the layer answered, and a page that never asks leaves « Activé · actif » alone over a key that is absent
// (dev audit D23). The sentences are written out here, not read back from the catalogue.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { SETTINGS_STATE } from "./state";

const held = vi.hoisted(() => ({ secrets: [] as { key: string; defined: boolean }[] }));
const setting = (key: string, raw: unknown, type = "boolean") => ({ file: "metadata", key, type, raw, label: key });
const TOPICS = [{
  id: "identite",
  files: [],
  settings: [
    setting("metadata.providers.omdb.enabled", true),
    setting("metadata.providers.tmdb.enabled", true),
    setting("metadata.priorities.episode_scraping.omdb", 1, "number"),
  ],
}];

vi.mock("./queries", () => ({
  useSettings: () => ({ data: TOPICS }),
  useSecrets: () => ({ data: held.secrets }),
  useConfigurationStatus: () => ({ data: undefined }),
}));
vi.mock("./banners", () => ({ SettingsBanners: () => null }));
// NO SOURCE REFUSES OUR KEY HERE: the page reads the sources' outcome (row 916), and these rows are not about it.
vi.mock("../../lib/recommendation-sources", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/recommendation-sources")>()),
  useRecommendationSources: () => ({ data: [] }),
}));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: {} }) }));
vi.mock("../../lib/store-access", () => ({ store: { touch: vi.fn() }, useStoreContent: () => 0 }));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: vi.fn() }, redraw: vi.fn(), panel: { close: vi.fn(), produce: vi.fn() }, dialog: undefined,
  icons: {}, bridge: {}, screens: {},
}));

/** The rubric's rows: the setting each is for, and its visible text. */
async function rows(): Promise<{ id: string; text: string }[]> {
  await i18next.changeLanguage("fr");
  const { SettingsPage } = await import("./page");
  const html = renderToStaticMarkup(createElement(SettingsPage));
  return (html.match(/<button[^>]*data-part="setting\/row".*?<\/button>/g) ?? [])
    .map((row) => ({
      id: row.match(/data-setting="([^"]*)"/)?.[1] ?? "",
      text: row.replace(/<[^>]*>/g, " ").replace(/&quot;/g, '"').replace(/\s+/g, " "),
    }));
}

const CANNOT_RUN = "Ne peut pas tourner : il manque « Clé API OMDb »"; // french-ok: the row's statement, with the key's name

beforeEach(() => {
  SETTINGS_STATE.topic = "identite";
  SETTINGS_STATE.modifs.clear();
});

describe("a rubric's rows over a provider enabled without its key", () => {
  it("says on OMDb's switch and on its priority row that it cannot run, and which key is missing", async () => {
    held.secrets = [{ key: "OMDB_API_KEY", defined: false }, { key: "TMDB_API_KEY", defined: true }];
    const text = await rows();
    expect(text.filter((row) => row.text.includes(CANNOT_RUN)).map((row) => row.id)).toEqual([
      "metadata:metadata.providers.omdb.enabled",
      "metadata:metadata.priorities.episode_scraping.omdb",
    ]);
    expect(text.find((row) => row.id.endsWith("providers.tmdb.enabled"))?.text).not.toContain("Ne peut pas tourner"); // french-ok: the statement a provider with its key must not carry
  });

  it("says nothing once the key is set", async () => {
    held.secrets = [{ key: "OMDB_API_KEY", defined: true }, { key: "TMDB_API_KEY", defined: true }];
    expect((await rows()).filter((row) => row.text.includes("Ne peut pas tourner"))).toEqual([]); // french-ok: the statement that must be gone
  });
});
