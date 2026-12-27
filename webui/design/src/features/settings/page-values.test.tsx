// The Réglages rows say a value with its unit, and the search reads what a row says (preprod reading of 2026-12-26).
//
// WHAT MAKES THIS NON-VACUOUS. A row's value was the bare figure — « 720 » for a session's life, « 15 » for a
// tracker's timeout — and the unit stood only beside the panel's field, or nowhere for a key with no unit suffix. The
// search matched a label and a key only, so « 72 » or « heures » found nothing. Each leg reads the page's own markup:
// a row with no unit fails the first, a search over labels and keys alone fails the second.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";
import { SETTINGS_STATE } from "./state";

const TOPICS = [{
  id: "service",
  files: [],
  settings: [
    { file: "web", key: "web.session_ttl_hours", type: "number", raw: 720 },
    { file: "tracker", key: "tracker.timeout_per_tracker", type: "number", raw: 15 },
    { file: "thresholds", key: "thresholds.circuit_breaker_cooldown", type: "number", raw: 300 },
    { file: "web", key: "web.port", type: "number", raw: 8710 },
    { file: "indexer", key: "indexer.db_path", type: "path", raw: null },
    { file: "indexer", key: "indexer.scan.read_rate_mb_per_sec", type: "number", raw: 50 },
    { file: "trailers", key: "trailers.ytdlp.socket_timeout_sec", type: "number", raw: 30 },
    { file: "tracker", key: "tracker.providers.c411.economy.min_ratio", type: "number", raw: 1, precision: 1 },
    { file: "tracker", key: "tracker.providers.c411.economy.min_seed_time", type: "duration", raw: "72h" },
  ],
}];

vi.mock("./queries", () => ({
  useSettings: () => ({ data: TOPICS }),
  useSecrets: () => ({ data: [] }),
  useConfigurationStatus: () => ({ data: undefined }),
}));
vi.mock("./banners", () => ({ SettingsBanners: () => null }));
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

/** The page's markup, in French, searched for a text. */
async function searched(query: string): Promise<string> {
  await i18next.changeLanguage("fr");
  SETTINGS_STATE.q = query;
  const { SettingsPage } = await import("./page");
  return renderToStaticMarkup(createElement(SettingsPage));
}

/** The value one row draws, tags and soft breaks out. */
function valueOf(html: string, identifier: string): string {
  const row = html.split('data-part="setting/row"').find((one) => one.includes(`data-setting="${identifier}"`)) ?? "";
  const value = (row.split('data-part="setting/value"')[1] ?? "").split("</button>")[0];
  return value.replace(/^[^>]*>/, "").replace(/<[^>]*>/g, "").replace(/​/g, "").trim();
}

/** The settings a search found, by identifier. */
const found = (html: string): string[] => [...html.matchAll(/data-setting="([^"]+)"/g)].map((match) => match[1]);

beforeEach(() => {
  SETTINGS_STATE.topic = null;
  SETTINGS_STATE.modifs.clear();
});

describe("a setting's row", () => {
  it("says the unit its key's suffix names, beside the figure", async () => {
    expect(valueOf(await searched("web"), "web:web.session_ttl_hours")).toBe("720 heures"); // french-ok: the row's value with its unit
  });

  it("says the unit of a key whose name carries none", async () => {
    const html = await searched("t");
    expect(valueOf(html, "tracker:tracker.timeout_per_tracker")).toBe("15 secondes"); // french-ok: the row's value with its unit
    expect(valueOf(html, "thresholds:thresholds.circuit_breaker_cooldown")).toBe("300 secondes"); // french-ok: the row's value with its unit
  });

  // « sec » is a unit word for a key that ends on it (a socket timeout), and it gave a read RATE the unit
  // « secondes »: « 50 secondes » under a note that says the figure is in Mo/s. A rate says its own unit.
  it("says a rate in its own unit, never the last word of its key", async () => {
    const html = await searched("e");
    expect(valueOf(html, "indexer:indexer.scan.read_rate_mb_per_sec")).toBe("50 Mo/s"); // french-ok: the row's value with its unit
    expect(valueOf(html, "trailers:trailers.ytdlp.socket_timeout_sec")).toBe("30 secondes"); // french-ok: the row's value with its unit
    expect(found(await searched("50 secondes"))).toEqual([]); // french-ok: the unit the row no longer says
  });

  it("adds no unit to a figure that has none, nor the word « ratio » to a ratio", async () => {
    const html = await searched("o");
    expect(valueOf(html, "web:web.port")).toBe("8710");
    expect(valueOf(html, "tracker:tracker.providers.c411.economy.min_ratio")).toBe("1,0");
  });
});

describe("the settings search", () => {
  it("finds a setting by the value its row says", async () => {
    expect(found(await searched("72"))).toContain("tracker:tracker.providers.c411.economy.min_seed_time");
    expect(found(await searched("720"))).toEqual(["web:web.session_ttl_hours"]);
  });

  it("finds a setting by its unit, and by its note", async () => {
    expect(found(await searched("heures"))).toEqual(expect.arrayContaining([
      "web:web.session_ttl_hours", "tracker:tracker.providers.c411.economy.min_seed_time",
    ]));
    const note = (fr.settings.notes as Record<string, string>)["web.port"] ?? "";
    expect(note).not.toBe("");
    expect(found(await searched(note.slice(0, 18).toLowerCase()))).toContain("web:web.port");
  });

  // The catalogue holds no-break spaces before « : ; ! ? » and inside quotation marks; a phone's keyboard types an
  // ordinary one, so a sentence read on the screen and typed back found nothing.
  it("finds a note typed with ordinary spaces where the catalogue holds no-break ones", async () => {
    const note = (fr.settings.notes as Record<string, string>)["indexer.db_path"] ?? "";
    const typed = note.replace(/\u00a0/g, " ");
    expect(typed).not.toBe(note);
    expect(found(await searched(typed))).toEqual(["indexer:indexer.db_path"]);
  });

  it("still finds nothing for a text no row says", async () => {
    expect(found(await searched("zzzz"))).toEqual([]);
  });
});
