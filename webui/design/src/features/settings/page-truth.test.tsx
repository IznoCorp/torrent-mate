// The Réglages page: the ranking card opens the ranking editor, and the search reads the secrets too.
//
// WHAT MAKES THIS NON-VACUOUS. The card carried `data-profile="global"` and opened the default quality profile; the
// search counted « N réglages sur M » over the settings alone, so « tmdb » found the provider's setting and never its
// key. The rows are read off the page's own markup.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { SETTINGS_STATE } from "./state";

const TOPICS = [{
  id: "identite",
  files: [],
  settings: [
    { file: "metadata", key: "metadata.priorities.episode_scraping.tmdb", type: "number", raw: 1 },
    { file: "metadata", key: "metadata.priorities.episode_scraping.omdb", type: "number", raw: 2 },
  ],
}];

/** How the settings' read stands: answered, still out, or refused. */
const read = vi.hoisted(() => ({ out: false, failure: undefined as unknown, topic: "" }));

vi.mock("./queries", () => ({
  useSettings: () => read.failure !== undefined ? { data: undefined, isError: true, error: read.failure, refetch: vi.fn() }
    : { data: read.out ? undefined : TOPICS, isError: false },
  useSecrets: () => ({ data: [{ key: "TMDB_API_KEY", defined: true }, { key: "QBITTORRENT_PASSWORD", defined: true }] }),
  useConfigurationStatus: () => ({ data: undefined }),
}));
vi.mock("./banners", () => ({ SettingsBanners: () => null }));
vi.mock("../../lib/recommendation-sources", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/recommendation-sources")>()),
  useRecommendationSources: () => ({ data: [] }),
}));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: {} }) }));
vi.mock("../../lib/store-access", () => ({
  store: { touch: vi.fn() },
  useStoreContent: (select: (content: unknown) => unknown) => select({ version: 0, state: { cfgTopic: read.topic } }),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: vi.fn() }, redraw: vi.fn(), panel: { close: vi.fn(), produce: vi.fn() }, dialog: undefined,
  icons: {}, bridge: {}, screens: {},
}));

/** The page's markup, in French. */
async function page(): Promise<string> {
  await i18next.changeLanguage("fr");
  const { SettingsPage } = await import("./page");
  return renderToStaticMarkup(createElement(SettingsPage));
}

/** The page's visible text. */
const text = (html: string) => html.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");

beforeEach(() => {
  read.out = false;
  read.failure = undefined;
  read.topic = "";
  SETTINGS_STATE.q = "";
  SETTINGS_STATE.modifs.clear();
});

describe("the card « Classement des releases »", () => {
  it("opens the ranking editor, not the default quality profile", async () => {
    const cards = (await page()).match(/<button[^>]*data-part="topic"[^>]*>/g) ?? [];
    const card = cards[cards.length - 1] ?? "";

    expect(card).toContain("data-ranking-editor");
    expect(card).not.toContain("data-profile");
  });
});

describe("the settings not read yet", () => {
  it("are said to be under way, not left out of the list without a word", async () => {
    expect(await page()).not.toContain('data-part="surface/reading"');
    read.out = true;

    expect(await page()).toContain('data-part="surface/reading"');
  });

  it("are no topic that does not exist, nor a search that found nothing", async () => {
    read.out = true;
    read.topic = "identite";
    const topic = await page();
    expect(topic).toContain('data-part="surface/reading"');
    expect(topic).not.toContain('data-part="empty-state"');

    read.topic = "";
    SETTINGS_STATE.q = "tmdb";
    const search = await page();
    expect(search).toContain('data-part="surface/reading"');
    expect(search).not.toContain('data-part="empty-state"');
  });

  it("say why they cannot be read, and offer to ask again", async () => {
    read.failure = { status: 502, title: "Bad Gateway" };
    const html = await page();

    expect(html).toContain('data-part="surface-error"');
    expect(html).not.toContain('data-part="surface/reading"');
  });
});

describe("the settings search", () => {
  it("finds a secret by its key, beside the settings", async () => {
    SETTINGS_STATE.q = "tmdb";
    const html = await page();

    expect(html).toContain('data-setting="metadata:metadata.priorities.episode_scraping.tmdb"');
    expect(html).toContain('data-secret="TMDB_API_KEY"');
    expect(html).not.toContain('data-secret="QBITTORRENT_PASSWORD"');
    // TWO FOUND OVER FOUR: two settings and two secrets are searched.
    expect(text(html)).toContain("2 résultats sur 4 réglages et secrets"); // french-ok: the count's sentence
  });

  it("finds a secret alone", async () => {
    SETTINGS_STATE.q = "qbittorrent";
    const html = await page();

    expect(html).toContain('data-secret="QBITTORRENT_PASSWORD"');
    expect(text(html)).toContain("1 résultat sur 4 réglages et secrets"); // french-ok: the count's sentence
  });
});
