// The « Classement des releases » tile of Réglages opens the RANKING screen, not the quality filter.
//
// WHAT THIS HOLDS: the tile's tap target. The tile once carried `data-profile="global"`, the verb that opens the global
// quality FILTER, so the screen it names (`/settings/ranking`) had no way in (dev audit D21). The tile's wording is
// written out here, not read back from the catalogue, so the test finds the tile the operator reads.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

vi.mock("./queries", () => ({
  useSettings: () => ({ data: [] }),
  useSecrets: () => ({ data: [] }),
  useConfigurationStatus: () => ({ data: undefined }),
}));
vi.mock("./banners", () => ({ SettingsBanners: () => null }));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: {} }) }));
vi.mock("../../lib/store-access", () => ({ store: { touch: vi.fn() }, useStoreContent: () => 0 }));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: vi.fn() }, redraw: vi.fn(), panel: { close: vi.fn(), produce: vi.fn() }, dialog: undefined,
  icons: {}, bridge: {}, screens: {},
}));

/** The opening tag of the topic row whose title reads `title`. */
async function tileOpening(title: string): Promise<string> {
  await i18next.changeLanguage("fr");
  const { SettingsPage } = await import("./page");
  const html = renderToStaticMarkup(createElement(SettingsPage));
  const tiles = html.match(/<button[^>]*data-part="topic"[^>]*>.*?<\/button>/g) ?? [];
  const tile = tiles.find((candidate) => candidate.includes(title));
  expect(tile, `a topic row titled ${title}`).toBeDefined();
  return (tile as string).match(/^<button[^>]*>/)?.[0] ?? "";
}

describe("the settings page's ranking tile", () => {
  it("is answered by the ranking editor's verb, not the quality filter's", async () => {
    const opening = await tileOpening("Classement des releases"); // french-ok: the tile's title as the operator reads it
    expect(opening).toContain("data-ranking-editor");
    expect(opening).not.toContain("data-profile");
  });
});
