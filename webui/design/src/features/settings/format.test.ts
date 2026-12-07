// The settings' own words, held against the 161 the seed holds — 159 when the
// engine rendered them, the seventh scheduler since (B-327), the eighth (the seed-obligation sweep), the ninth (the suggestions refresh), and a tracker's
// alert threshold, the setting the « Trackers » page offers beside its floor.
//
// WHAT MAKES THIS NON-VACUOUS. The expected values are the `displayedValue`
// strings COMMITTED IN THE SEED — extracted from `engine/legacy.js@c0a5062ac` by a declared
// projection and held byte for byte against it while that file lived. So this
// asserts against the engine's own rendering, one artefact removed, rather than against
// something this file decided.
//
// AND IT COUNTS WHAT IT COMPARED. « Every field matches » is what a test over an
// empty list also reports, so the corpus is asserted first.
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

type Setting = {
  key: string;
  type: string;
  raw: unknown;
  displayedValue: string;
  precision?: number;
};

// THE FIELDS THE ENGINE RENDERED, which is what this file compares against.
// A setting the maquette DEMANDS of the backend carries no `displayedValue`:
// nothing rendered it, because it does not exist in any configuration file yet.
// Filtering on that is what keeps the comparison honest — asserting a rendering
// for a field nobody has ever rendered would be asserting this test's own guess.
const FIELDS: Setting[] = (SETTINGS as { settings: Setting[] }[])
  .flatMap((topic) => topic.settings)
  .filter((setting) => setting.displayedValue !== undefined);

// The seven fields whose rendering carries a decimal the value does not. JSON
// holds one number for `4` and `4.0`, so the contract carries a `precision` and
// the seed answers it. They are NAMED here — not excluded — because a field
// that needs a second datum to render is worth reading by name, and because the
// loop below asserts them like every other field: excluding them was how the
// whole point of `precision` came to be asserted by a hardcoded literal.
const WITH_PRECISION = new Set([
  "library.video.max_size_movie_gb",
  "library.video.max_size_episode_gb",
  "tracker.providers.c411.economy.target_ratio",
  "tracker.providers.c411.economy.min_ratio",
  "ingest.min_ratio",
  "fuzzy_match.short_title_threshold",
  "fuzzy_match.long_title_threshold",
]);

// THE SAME VALUE, IN FRENCH WRITING: the engine wrote a number's decimal with a
// point, the interface writes it with a comma. Only a `number` setting's — a
// version, an address or a path keeps its dots.
const inFrench = (field: Setting): string =>
  field.type === "number" ? field.displayedValue.replace(".", ",") : field.displayedValue;

describe("settingInWords", () => {
  it("has a corpus to compare", () => {
    expect(FIELDS.length).toBe(172);
  });

  it("says every field exactly as the engine did", () => {
    const wrong: string[] = [];
    for (const field of FIELDS) {
      // WHAT THE PAGE PASSES, and nothing else. This loop used to DERIVE a
      // `schedule` kind from the shape of the value — five whitespace-separated
      // groups starting with a digit or a star — and the application derives
      // nothing: `page.tsx` passes `setting.type` verbatim. So the test agreed
      // with itself while the six cron settings rendered as `15 * * * *` on
      // screen. The kind is a fact about the setting; it is carried by the
      // fixture, and read from it here.
      const said = settingInWords(field.type, field.raw, field.precision);
      if (said !== inFrench(field)) {
        wrong.push(`${field.key}: « ${said} » !== « ${inFrench(field)} »`);
      }
    }
    expect(wrong).toEqual([]);
  });

  it("recovers what the rendered form had lost", () => {
    // « multi, vf, vostfr +1 » — the fourth element was unrecoverable from the
    // contract. It is in `raw`, and reading `raw` is recovery, not the
    // re-derivation B-087 forbids.
    const lossy = FIELDS.find((field) => field.key === "library.audio.profile_priority");
    expect(lossy).toBeDefined();
    expect(lossy!.raw).toEqual(["multi", "vf", "vostfr", "vo"]);
    expect(settingInWords("list", lossy!.raw)).toBe("multi, vf, vostfr +1");  // french-ok: rendered output
  });

  it("names the seven fields whose precision the value cannot carry", () => {
    // AND READS THE SEED'S OWN `precision`, never a literal. Passing `1` here
    // proved that `settingInWords` can honour a precision — it proved nothing
    // about whether the seed carries one, so stripping `precision` from the
    // fixture left this suite green while the screen drew « 4 » for « 4.0 ».
    for (const key of WITH_PRECISION) {
      const field = FIELDS.find((one) => one.key === key);
      expect(field).toBeDefined();
      expect(field!.precision).toBeGreaterThan(0);
      // Without it the number says itself, which is why the field exists.
      expect(settingInWords("number", field!.raw)).toBe(String(field!.raw));
      expect(settingInWords("number", field!.raw, field!.precision))
        .toBe(inFrench(field!));
    }
  });

  it("writes a number's decimal with a comma, never rounded, and keeps a text's dots", () => {
    expect(settingInWords("number", 0.67)).toBe("0,67");
    expect(settingInWords("number", 1.25, 1)).toBe("1,25");
    expect(settingInWords("text", "1.0")).toBe("1.0");
  });

  it("has a schedule to say, and says it in words", () => {
    // The corpus floor for the kind that had none: NINE cron settings — six
    // until « Réglages » caught up with the machine's seventh scheduler
    // (B-327), seven until the eighth, the seed-obligation sweep, eight until the ninth, the suggestions refresh — and a rendering that is not the raw expression. A `schedule`
    // that renders as itself is the defect this file was written blind to.
    const withASchedule = FIELDS.filter((field) => field.type === "schedule");
    expect(withASchedule.length).toBe(9);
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
    const topics = SETTINGS as { id: string; settings: Setting[] }[];
    const scheduleTopics = topics.filter((topic) => topic.settings.some((setting) => setting.type === "schedule"));
    expect(scheduleTopics.map((topic) => topic.id)).toEqual(["passages"]);
    expect(scheduleTopics[0]!.settings.every((setting) => setting.type === "schedule")).toBe(true);
  });
});

describe("scheduleInWords", () => {
  it("says the four shapes the data holds", () => {
    expect(scheduleInWords("15 * * * *")).toBe("toutes les heures, à la 15ᵉ minute");  // french-ok: the app's rendered output
    expect(scheduleInWords("0 3 * * *")).toBe("chaque jour à 03 h 00");  // french-ok: the app's rendered output
    expect(scheduleInWords("10 3,15 * * *")).toBe("à 03 h 10 et 15 h 10");  // french-ok: the app's rendered output
    expect(scheduleInWords("30 4 * * 0")).toBe("le dimanche à 04 h 30");  // french-ok: the app's rendered output
  });

  it("answers with the expression itself when it cannot read one", () => {
    // A schedule nobody can read is not a schedule that runs at midnight.
    for (const unreadable of ["*/5 * * * *", "0 3 1 * *", "not a cron", "0 3 * *"]) {
      expect(scheduleInWords(unreadable)).toBe(unreadable);
    }
  });
});
