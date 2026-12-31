// What a setting takes among few is chosen, and said in the interface's words (preprod reading, 2026-12-27).
//
// WHAT MAKES THIS NON-VACUOUS. « nimporte » was taken for a category and « zzz » for a codec, in a free text field;
// a category was drawn by its identifier; the ranking's criteria were drawn as the file's code, under a note sending to
// the file. Each is read on the field's markup or on the produced panel.
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeAll, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { producerFor, type PanelDescriptor } from "../../ui/panel/contract";
import { settingsQuery } from "./queries";
import { settingSaid } from "./labels";
import { refusalOf } from "./state";
import type { Setting } from "./types";

const drawing = vi.hoisted(() => ({ field: undefined as undefined | ((block: unknown) => ReactElement) }));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: vi.fn() }, redraw: vi.fn(), panel: { close: vi.fn(), produce: vi.fn() }, dialog: undefined,
  icons: {}, bridge: {}, screens: {},
}));
vi.mock("../../lib/verbs", () => ({ registerVerb: vi.fn() }));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: {} }) }));
vi.mock("../../lib/store-access", () => ({ store: { touch: vi.fn() }, useStoreContent: () => 0 }));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ forbidden: [], holds: () => true }),
}));
vi.mock("../../ui/panel/contract", async (importOriginal) => {
  const real = await importOriginal<typeof import("../../ui/panel/contract")>();
  return {
    ...real,
    registerBlock: (kind: string, draw: (block: unknown) => ReactElement) => {
      if (kind === "field") drawing.field = draw;
    },
  };
});

const GENRE = {
  file: "categories", key: "genre_mapping.tmdb_movies.16", type: "text", raw: "movies_animation",
  choices: ["movies", "movies_animation", "concerts"],
} as Setting;
const CODEC = { file: "encoding", key: "library.video.preferred_codec", type: "text", raw: "hevc", choices: ["hevc", "av1"] } as Setting;
const CRON = { file: "schedules", key: "schedules.jobs.search.cron", type: "schedule", raw: "5 4 * * *", fallback: "20 * * * *" } as Setting;
const CRITERIA = {
  file: "ranking", key: "ranking.criteria", type: "structure", raw: [{ field: "resolution", weight: 4, values: { "2160p": 8 } }],
} as Setting;

/** The panel's field over one setting. */
const field = (setting: Setting) => renderToStaticMarkup(createElement(() => drawing.field!({ type: "field", setting })));

beforeAll(async () => {
  await i18next.changeLanguage("fr");
  await import("./panel-field");
  await import("./panel-setting");
});

describe("a setting that takes a value among few", () => {
  it("is a list to choose in, its categories named as the disks' panel names them", () => {
    const html = field(GENRE);

    expect(html).toMatch(/<select[^>]*data-part="field\/input"/);
    expect(html).toContain('<option value="movies_animation" selected="">Films d&#x27;animation</option>'); // french-ok: rendered
    // A CATEGORY THE CONFIGURATION ADDS has no word of ours: it is said as it was named.
    expect(html).toContain('<option value="concerts">concerts</option>');
  });

  it("keeps the value the file holds when the catalogue does not know it", () => {
    expect(field({ ...CODEC, raw: "zzz" })).toContain('<option value="zzz" selected="">zzz</option>');
  });

  it("words the languages of the posters, the medium's own among them", () => {
    const html = field({ file: "scraper", key: "scraper.artwork_language", type: "text", raw: "original", choices: ["original", "fr", "en"] } as Setting);

    expect(html).toContain('<option value="original" selected="">Langue d&#x27;origine du média</option>'); // french-ok: rendered
    expect(html).toContain('<option value="fr">Français</option>'); // french-ok: rendered
  });

  it("refuses another where it is typed", () => {
    expect(refusalOf(CODEC, "zzz")?.key).toBe("settings.field.notAnOption");
    expect(refusalOf(GENRE, "nimporte")?.key).toBe("settings.field.notAnOption");
    expect(refusalOf(CODEC, "av1")).toBeNull();
  });

  it("is said in words on its row", () => {
    expect(settingSaid(GENRE, GENRE.raw)).toBe("Films d'animation"); // french-ok: the rendered row
    expect(settingSaid({ file: "categories", key: "anime_rule.applies_to", type: "text", raw: "tv" } as Setting, "tv")).toBe("Séries"); // french-ok: the rendered row
  });
});

describe("a disk that takes both animated series categories", () => {
  it("names them once", () => {
    const disks = { file: "disks", key: "disks", type: "structure", raw: [{ categories: ["tv_shows_animation", "anime"] }] } as Setting;

    expect(field(disks).match(/Séries d&#x27;animation/g)).toHaveLength(1); // french-ok: rendered
  });
});

describe("a schedule emptied", () => {
  it("reads as the default schedule on its row, never as one not set", () => {
    expect(settingSaid(CRON, null)).toBe("horaire par défaut (toutes les heures, à la 20ᵉ minute)"); // french-ok: the rendered row
    expect(settingSaid(CRON, CRON.raw)).toBe("chaque jour à 04 h 05"); // french-ok: the rendered row
  });
});

describe("the panel « Critères de classement »", () => {
  it("sends to the screen that edits them, and draws no code", () => {
    const cache = { held: (key: readonly unknown[]) => (key[0] === settingsQuery.queryKey[0] ? [{ id: "trackers", files: [], settings: [CRITERIA] }] : undefined) };
    const blocks = (producerFor("setting")!("ranking:ranking.criteria", cache as never) as PanelDescriptor).blocs!
      .filter((block) => block !== null && block !== undefined) as { type: string; actions?: ({ target?: object } | null)[] }[];

    expect(blocks.map((block) => block.type)).not.toContain("field");
    expect(blocks.flatMap((block) => block.actions ?? []).flatMap((action) => Object.keys(action?.target ?? {}))).toContain("ranking-editor");
  });
});

describe("« VF »", () => {
  it("is described with the same words by the quality profile and by the setting", () => {
    const tokens = "VF, MULTI, VFF, VFQ, VFI, VF2, VOF, TRUEFRENCH, FRENCH";
    const notes = i18next.getResource("fr", "translation", "settings.notes") as Record<string, string>;

    expect(i18next.t("screens.profile.audioOptions.VF")).toContain(tokens);
    expect(notes["acquire.accepted_audio"]).toContain(tokens);
  });
});
