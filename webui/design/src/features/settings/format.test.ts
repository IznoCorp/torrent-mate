// The settings' own words, held against the values the seed holds.
//
// WHAT MAKES THIS NON-VACUOUS. The contract serves no rendering (K8-G7), so the
// expected strings are the interface's own, written out here: one per kind of
// value the seed holds, read off the seed by its key, and the corpus is counted
// first — « every field is said » is what a test over an empty list also reports.
import { describe, expect, it } from "vitest";
import SETTINGS from "../../mocks/seeds/settings.json";
import i18next from "i18next";
import FRENCH from "../../i18n/fr.json";
import { scheduleInWords, settingInWords } from "../../lib/setting-words";

// THE RESOURCES, WITHOUT THE BROWSER BOOTSTRAP. `src/i18n/index.ts` publishes
// the instance on `window`, which does not exist in a runner — and a test that
// cannot be collected without a browser is B-077 exactly. It is initialised
// from the same resource file the application loads, which is what the
// assertions are about.
await i18next.init({
  lng: "fr",
  resources: { fr: { translation: FRENCH } },
  interpolation: { escapeValue: false },
});

type Setting = { key: string; type: string; raw: unknown; precision?: number };

const TOPICS = SETTINGS as unknown as { id: string; settings: Setting[] }[];
const FIELDS: Setting[] = TOPICS.flatMap((topic) => topic.settings);

/** What the interface says for one seeded setting, as the page passes it. */
const said = (key: string): string => {
  const field = FIELDS.find((one) => one.key === key)!;
  return settingInWords(field.type, field.raw, field.precision);
};

// The seven fields whose rendering carries a decimal the value does not. JSON
// holds one number for `4` and `4.0`, so the contract carries a `precision` and
// the seed answers it. NAMED, and read with the seed's own `precision`: stripping
// it from the fixture would draw « 4 » for « 4,0 ».
const WITH_PRECISION: Readonly<Record<string, string>> = {
  "library.video.max_size_movie_gb": "4,0",
  "library.video.max_size_episode_gb": "2,0",
  "tracker.providers.c411.economy.target_ratio": "2,0",
  "tracker.providers.c411.economy.min_ratio": "1,0",
  "ingest.min_ratio": "0,0",
  "fuzzy_match.short_title_threshold": "95,0",
  "fuzzy_match.long_title_threshold": "90,0",
};

describe("settingInWords", () => {
  it("has a corpus, and says every field of it", () => {
    expect(FIELDS.length).toBe(177); // 190 less the entries of the four unread orders (row 808) and the metadata switches nothing reads
    for (const field of FIELDS) {
      const words = settingInWords(field.type, field.raw, field.precision);
      expect(words, field.key).not.toBe("");
      expect(words, field.key).not.toContain("[object");
    }
  });

  it("says each kind of value in the interface's own words", () => {
    expect([
      said("categories.movies.folder_name"),
      said("anime_rule.enabled"),
      said("thresholds.min_free_space_disk_gb"),
      said("tracker.priority"),
      said("custom_categories"),
      said("disks"),
      said("acquire.db_path"),
      said("tracker.providers.c411.economy.min_seed_time"),
      said("schedules.jobs.search.cron"),
    ]).toEqual([
      "movies", "actif", "100", "c411, draupnirr.xyz", "aucun", "4 entrées", "aucune valeur", "72 heures", // french-ok: rendered output
      "à 03 h 10 et 15 h 10", // french-ok: rendered output
    ]);
  });

  it("counts one entry in the singular", () => {
    expect(settingInWords("list", [{}])).toBe("1 entrée"); // french-ok: rendered output
  });

  it("says an empty text as one not set, never as nothing", () => {
    expect(settingInWords("text", "")).toBe("aucune valeur"); // french-ok: rendered output
  });

  it("names the first members of a long list and counts the rest", () => {
    const list = FIELDS.find((field) => field.key === "library.audio.profile_priority")!;
    expect(list.raw).toEqual(["multi", "vf", "vostfr", "vo"]);
    expect(said(list.key)).toBe("multi, vf, vostfr +1");  // french-ok: rendered output
  });

  it("names the seven fields whose precision the value cannot carry", () => {
    for (const [key, words] of Object.entries(WITH_PRECISION)) {
      const field = FIELDS.find((one) => one.key === key);
      expect(field).toBeDefined();
      expect(field!.precision).toBeGreaterThan(0);
      // Without it the number says itself, which is why the field exists.
      expect(settingInWords("number", field!.raw)).toBe(String(field!.raw));
      expect(said(key)).toBe(words);
    }
  });

  it("writes a number's decimal with a comma, never rounded, and keeps a text's dots", () => {
    expect(settingInWords("number", 0.67)).toBe("0,67");
    expect(settingInWords("number", 1.25, 1)).toBe("1,25");
    expect(settingInWords("text", "1.0")).toBe("1.0");
  });

  it("has a schedule to say, and says it in words", () => {
    // The corpus floor for the kind that had none: one cadence per scheduled job,
    // and a rendering that is not the raw expression.
    const withASchedule = FIELDS.filter((field) => field.type === "schedule");
    expect(withASchedule.length).toBe(12);
    for (const field of withASchedule) {
      expect(settingInWords(field.type, field.raw)).not.toBe(String(field.raw));
    }
  });

});

describe("the schedules, as a list", () => {
  it("lives in the topic the `settings-schedules` state opens, and nowhere else", () => {
    // That state exists so the responsive rule reads every schedule's row at every width (row 61: a
    // row's schedule was cut by an ellipsis and no state drew the list). Aimed at a topic that
    // lost its schedules, the rule would pass on nothing.
    const scheduleTopics = TOPICS.filter((topic) => topic.settings.some((setting) => setting.type === "schedule"));
    expect(scheduleTopics.map((topic) => topic.id)).toEqual(["passages"]);
    expect(scheduleTopics[0]!.settings.every((setting) => setting.type === "schedule" || setting.type === "boolean")).toBe(true);
  });
});

describe("scheduleInWords", () => {
  it("says the four shapes the data holds", () => {
    expect(scheduleInWords("15 * * * *")).toBe("toutes les heures, à la 15ᵉ minute");  // french-ok: the app's rendered output
    expect(scheduleInWords("0 3 * * *")).toBe("chaque jour à 03 h 00");  // french-ok: the app's rendered output
    expect(scheduleInWords("10 3,15 * * *")).toBe("à 03 h 10 et 15 h 10");  // french-ok: the app's rendered output
    expect(scheduleInWords("30 4 * * 0")).toBe("le dimanche à 04 h 30");  // french-ok: the app's rendered output
  });

  it("says every other schedule the scheduler takes, for the code typed by hand", () => {
    const said = {
      "* * * * *": "toutes les minutes", // french-ok: the app's rendered output
      "*/5 * * * *": "toutes les 5 minutes", // french-ok: the app's rendered output
      "20 */6 * * *": "toutes les 6 heures, à partir de 00 h 20", // french-ok: the app's rendered output
      "0,30 8,9 * * *": "toutes les 30 minutes, pendant les heures 8 et 9", // french-ok: the app's rendered output
      "5,20 * * * *": "aux minutes 5 et 20 de chaque heure", // french-ok: the app's rendered output
      "0 3 1 * *": "à 03 h 00, le 1er du mois", // french-ok: the app's rendered output
      "0 3 * * 1-5": "à 03 h 00, les lundi, mardi, mercredi, jeudi et vendredi", // french-ok: the app's rendered output
      "0 3 * * 7": "le dimanche à 03 h 00", // french-ok: the app's rendered output
      "0 3 1 1,7 *": "à 03 h 00, le 1er du mois, en janvier et juillet", // french-ok: the app's rendered output
      "0 3 1 * 1": "à 03 h 00, le 1er du mois ou le lundi", // french-ok: the app's rendered output
    };
    for (const [code, words] of Object.entries(said)) expect(scheduleInWords(code)).toBe(words);
  });

  it("answers with the expression itself when it cannot read one", () => {
    // A schedule nobody can read is not a schedule that runs at midnight.
    for (const unreadable of ["not a cron", "0 3 * *", "40 3 31 2 *"]) {
      expect(scheduleInWords(unreadable)).toBe(unreadable);
    }
  });
});

describe("a duration in words (row 836, L15)", () => {
  it("says the configuration's written duration in the catalogue's units, never raw", async () => {
    await i18next.changeLanguage("fr");
    expect(["72h", "48h", "5d", "2w", "90m", "30s"].map((raw) => settingInWords("duration", raw))).toEqual(
      [["h", 72], ["h", 48], ["d", 5], ["w", 2], ["m", 90], ["s", 30]].map(([unit, count]) => i18next.t(`settingValue.duration.${unit}`, { count })));
    // SINGULAR AND PLURAL, written out: « 1 heure », « 1 jour », « 72 heures ».
    expect(["1h", "1d", "72h"].map((raw) => settingInWords("duration", raw))).toEqual(["1 heure", "1 jour", "72 heures"]); // french-ok: rendered output
  });

  it("says bare seconds in the largest whole unit, and a value it cannot read as served", () => {
    expect(settingInWords("duration", 259_200)).toBe(i18next.t("settingValue.duration.d", { count: 3 }));
    expect(settingInWords("duration", 5_400)).toBe(i18next.t("settingValue.duration.m", { count: 90 }));
    expect(settingInWords("duration", "soon")).toBe("soon");
  });
});

// ONE WORDING FOR ZERO: a duration of nothing read « 0 heure » when the file wrote « 0h » and « 0 seconde » when it
// wrote whole seconds — one value, two sentences.
describe("a zero duration", () => {
  it.each([0, "0s", "0m", "0h", "0d", "0w"])("says %s the one way", (written) => {
    expect(settingInWords("duration", written)).toBe("0 seconde"); // french-ok: the one wording of a zero duration
  });

  it("keeps a real duration in its own unit", () => {
    expect(settingInWords("duration", "72h")).toBe("72 heures"); // french-ok: the rendered duration
    expect(settingInWords("duration", 3600)).toBe("1 heure"); // french-ok: the rendered duration
  });
});

// Preprod reading of 2026-12-26: « 61 25 * * * » was worded « chaque jour à 25 h 61 », a time no clock has; and the
// panel's « Valeur enregistrée » cut a list at three members under a field listing every one.
describe("a value said as it is", () => {
  it("says a schedule whose figures no clock has as the expression itself", async () => {
    const { scheduleInWords } = await import("../../lib/setting-words");
    expect(scheduleInWords("61 25 * * *")).toBe("61 25 * * *");
    expect(scheduleInWords("0 24 * * *")).toBe("0 24 * * *");
    expect(scheduleInWords("60 * * * *")).toBe("60 * * * *");
    expect(scheduleInWords("40 3 * * *")).not.toBe("40 3 * * *");
  });

  it("names every member of a list where the whole list is asked, and cuts it on a row", async () => {
    const { settingInWords } = await import("../../lib/setting-words");
    const members = ["x265", "x264", "av1", "vp9"];
    expect(settingInWords("list", members, undefined, true)).toBe("x265, x264, av1, vp9");
    expect(settingInWords("list", members)).not.toContain("vp9");
  });
});

// The ranking editor printed a size threshold as the file writes it (« ≥ 1GB »): a size is said in the interface's unit.
describe("a ranking threshold", () => {
  it("says a size in the interface's unit, and a figure as it is", async () => {
    const { thresholdInWords } = await import("../../lib/setting-words");
    expect(thresholdInWords("1GB")).toBe("1 Go"); // french-ok: the size as the interface writes it
    expect(thresholdInWords("1.5gb")).toBe("1,5 Go"); // french-ok: the size as the interface writes it
    expect(thresholdInWords("700MB")).toBe("700 Mo"); // french-ok: the size as the interface writes it
    expect(thresholdInWords(5)).toBe("5");
    expect(thresholdInWords("x265")).toBe("x265");
  });
});
