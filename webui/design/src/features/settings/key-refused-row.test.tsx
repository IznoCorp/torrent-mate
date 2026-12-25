// The note under a provider's switch whose source refuses our key says it in the danger tone (row 916).
//
// Système and the secret's chip say the refusal in red; the switch's note wore the amber of « cannot run », which a
// reader took for a lesser thing. WHAT THIS HOLDS: the page's wiring of the tone, over the rows the page draws.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { SETTINGS_STATE } from "./state";

const TOPICS = [{
  id: "identite",
  files: [],
  settings: [{ file: "metadata", key: "metadata.providers.trakt.enabled", type: "boolean", raw: true, label: "trakt" }],
}];

vi.mock("./queries", () => ({
  useSettings: () => ({ data: TOPICS }),
  useSecrets: () => ({ data: [{ key: "TRAKT_CLIENT_ID", defined: true }] }),
  useConfigurationStatus: () => ({ data: undefined }),
}));
vi.mock("./banners", () => ({ SettingsBanners: () => null }));
vi.mock("../../lib/recommendation-sources", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/recommendation-sources")>()),
  useRecommendationSources: () => ({
    data: [{ provider: "trakt", outcome: "refused", httpStatus: 403, at: 1_786_347_600 }],
  }),
}));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: {} }) }));
vi.mock("../../lib/store-access", () => ({ store: { touch: vi.fn() }, useStoreContent: () => 0 }));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: vi.fn() }, redraw: vi.fn(), panel: { close: vi.fn(), produce: vi.fn() }, dialog: undefined,
  icons: {}, bridge: {}, screens: {},
}));

beforeEach(() => {
  SETTINGS_STATE.topic = "identite";
  SETTINGS_STATE.modifs.clear();
});

describe("Trakt's switch over a refused key", () => {
  it("says the refusal in the danger tone, not the warning's", async () => {
    await i18next.changeLanguage("fr");
    const { SettingsPage } = await import("./page");
    const html = renderToStaticMarkup(createElement(SettingsPage));
    const note = html.match(/<span class="([^"]*)" data-part="setting\/key-refused">/);

    expect(note?.[1]).toContain("text-danger-text");
    expect(note?.[1]).not.toContain("text-warning-text");
  });
});
