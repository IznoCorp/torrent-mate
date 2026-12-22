// A setting's subject: a tracker keyed by its domain is ONE subject (B-606).
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import { settingLabels, settingNote } from "./labels";
import { scheduleInWords } from "../../lib/setting-words";
import type { Setting } from "./types";

/**
 * A tracker setting, as the settings read answers one.
 *
 * @param key The setting's key.
 * @returns The setting.
 */
function trackerSetting(key: string): Setting {
  return { file: "tracker", key, type: "boolean", raw: true };
}

describe("a tracker's subject", () => {
  it("keeps a domain whole, on every field a tracker owns", () => {
    expect(settingLabels.subject(trackerSetting("tracker.providers.v3x.club.cross_seed"))).toBe("v3x.club");
    expect(settingLabels.subject(trackerSetting("tracker.providers.draupnirr.xyz.enabled"))).toBe("draupnirr.xyz");
    // « ACCEPTE LES UPLOADS » is a field a tracker owns too (L23, round 11 OPEN 2 = B).
    expect(settingLabels.subject(trackerSetting("tracker.providers.v3x.club.accepts_uploads"))).toBe("v3x.club");
    expect(settingLabels.subject(trackerSetting("tracker.providers.digitalcore.club.economy.min_ratio")))
      .toMatch(/^digitalcore\.club · /);
  });

  it("names a dotless tracker as before, and records no domain as unnamed", () => {
    expect(settingLabels.subject(trackerSetting("tracker.providers.c411.cross_seed"))).toBe("C411");
    expect(settingLabels.subject(trackerSetting("tracker.providers.c411.economy.min_ratio"))).toMatch(/^C411 · /);
    expect([...settingLabels.unnamedSubjects].filter((segment) => ["v3x", "club", "xyz"].includes(segment))).toEqual([]);
  });
});

describe("a setting's words, in the interface's language", () => {
  it("labels and explains in English once the interface reads English", async () => {
    await i18next.changeLanguage("en");
    try {
      expect(settingLabels.label(trackerSetting("tracker.providers.c411.enabled"))).toBe("C411 — Enabled");
      expect(settingNote("thresholds.min_free_space_disk_gb")).toBe("Below it, nothing more is filed onto a storage disk.");
    } finally {
      await i18next.changeLanguage("fr");
    }
  });

  it("gives every tracker, category and genre of a table the table's note", () => {
    expect(settingNote("tracker.providers.v3x.club.cross_seed")).toBe(settingNote("tracker.providers.c411.cross_seed"));
    expect(settingNote("tracker.providers.v3x.club.cross_seed")).toBeDefined();
    expect(settingNote("categories.anime.folder_name")).toBeDefined();
    expect(settingNote("genre_mapping.tmdb_tv.16")).toBeDefined();
    expect(settingNote("web.port")).toBeUndefined();
  });

  it("labels the trailer search query as YouTube's, never the tracker's", () => {
    const label = settingLabels.label({ file: "trailers", key: "trailers.search_query_format", type: "text", raw: "" });
    expect(label).toContain("YouTube");
    expect(label).not.toMatch(/tracker/i);
  });

  it("names a scheduled job's cadence after the job", () => {
    expect(settingLabels.label({ file: "schedules", key: "schedules.jobs.grab.cron", type: "schedule", raw: "0 3 * * *" }))
      .toBe("Récupération des releases — Horaire"); // french-ok: the rendered words
  });
});

describe("a schedule, in English", () => {
  it("writes its times as English writes them", async () => {
    await i18next.changeLanguage("en");
    try {
      expect(scheduleInWords("20 3,15 * * *")).toBe("at 03:20 and 15:20");
    } finally {
      await i18next.changeLanguage("fr");
    }
  });
});
