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

describe("the search's cadence", () => {
  // `tiers` is the trailers' and the ranking's word for ranks of trackers; here it is how often a search is retried.
  it.each([["fr", "Fréquence des recherches"], ["en", "Search frequency"]])("is named for what it sets, in %s", // french-ok: the rendered words
    async (language, words) => {
      await i18next.changeLanguage(language);
      expect(settingLabels.label({ file: "acquire", key: "acquire.cadence.tiers", type: "structure", raw: [] })).toBe(words);
      await i18next.changeLanguage("fr");
    });
});

describe("what only advises", () => {
  // « Taille maximale d'un film » named the re-encoding advice and the ceiling of a download alike (dev, 2026-12-30).
  it.each(["fr", "en"])("never shares its name with a limit of what is downloaded, in %s", async (language) => {
    await i18next.changeLanguage(language);
    try {
      const named = (file: string, key: string) => settingLabels.label({ file, key, type: "number", raw: 1 }).replace(/ \(.*\)$/, "");
      for (const [advice, ceiling] of [["max_size_movie_gb", "max_film_size_gb"], ["max_size_episode_gb", "max_episode_size_gb"]])
        expect(named("encoding", `library.video.${advice}`)).not.toContain(named("acquire", `acquire.${ceiling}`));
    } finally {
      await i18next.changeLanguage("fr");
    }
  });
});

describe("a setting's words, in the interface's language", () => {
  it("labels and explains in English once the interface reads English", async () => {
    await i18next.changeLanguage("en");
    try {
      expect(settingLabels.label(trackerSetting("tracker.providers.c411.enabled"))).toBe("C411 — State");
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
    expect(settingNote("web.host")).toBeUndefined();
  });

  it("labels the trailer search query as YouTube's, never the tracker's", () => {
    const label = settingLabels.label({ file: "trailers", key: "trailers.search_query_format", type: "text", raw: "" });
    expect(label).toContain("YouTube");
    expect(label).not.toMatch(/tracker/i);
  });

  it("names a scheduled job's cadence after the job", () => {
    expect(settingLabels.label({ file: "schedules", key: "schedules.jobs.grab.cron", type: "schedule", raw: "0 3 * * *" }))
      .toBe("Téléchargement des titres trouvés — Horaire"); // french-ok: the rendered words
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

// The rehearsal's screen reading (finding 12): « scope — category / download root / instance tags / v0 seed pure »,
// machine words on four rows, and on an environment whose `local.json5` holds the client the file's own name read
// as a subject before them.
describe("a torrent client's scope", () => {
  const SCOPE = ["category", "download_root", "instance_tags", "ratio_tag", "v0_seed_pure"];
  const TOPIC = { id: "acquisition", fileNames: ["acquire", "tracker", "torrent"], files: [], settings: [] };

  it("is named in the interface's words, leaf by leaf, and records no unnamed subject", () => {
    settingLabels.unnamedSubjects.clear();
    for (const leaf of SCOPE) {
      const key = `torrent.clients.qbittorrent.scope.${leaf}`;
      const label = settingLabels.label({ file: "torrent", key, type: "text", raw: "" });
      expect(label, key).toBe(`qBittorrent · ${i18next.t("settings.subjects.scope")} — ${i18next.t(`settings.labels.${leaf}`)}`);
      expect(label, key).not.toContain(leaf.replace(/_/g, " "));
    }
    expect([...settingLabels.unnamedSubjects]).toEqual([]);
  });

  it("reads the same under the local override: the home file's name is no subject", () => {
    const key = "torrent.clients.qbittorrent.scope.category";
    const held = settingLabels.subject({ file: "local", key, type: "text", raw: "", topic: TOPIC });
    expect(held).toBe(settingLabels.subject({ file: "torrent", key, type: "text", raw: "", topic: TOPIC }));
    expect(settingLabels.subject({
      file: "local", key: "tracker.providers.c411.enabled", type: "boolean", raw: true, topic: TOPIC,
    })).toBe("C411");
  });

  it("keeps a leading segment that names no file of the rubric", () => {
    const TOPIC_OF = { id: "identite", fileNames: ["scraper"], files: [], settings: [] };
    expect(settingLabels.subject({ file: "local", key: "fuzzy_match.movies.threshold", type: "number", raw: 1, topic: TOPIC_OF }))
      .toBe(settingLabels.subject({ file: "scraper", key: "fuzzy_match.movies.threshold", type: "number", raw: 1, topic: TOPIC_OF }));
  });
});

// « Rapprochement approximatif »: the three labels say what `conf/models/fuzzy.py` holds. Two are likeness scores
// (0-100) a short and a long title must reach; one is the length under which a title counts as short. They read
// the other way round: a score was called a length, and the length « un titre raccourci ».
describe("the fuzzy-match thresholds", () => {
  const label = (key: string) => i18next.t(`settings.labels.${key}`, { lng: "fr" });

  it("names the two scores as scores", () => {
    expect(label("short_title_threshold")).toMatch(/^Score de ressemblance exigé .* titre court/); // french-ok: the label's own words
    expect(label("long_title_threshold")).toMatch(/^Score de ressemblance exigé .* titre long/); // french-ok: the label's own words
  });

  it("names the length as the length under which a title is short", () => {
    expect(label("short_title_length")).toMatch(/^Longueur .* titre .* court/); // french-ok: the label's own words
    expect(label("short_title_length")).not.toContain("raccourci"); // french-ok: the false word
  });
});
