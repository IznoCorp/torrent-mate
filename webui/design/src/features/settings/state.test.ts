// The settings working state's three answers, held on every branch they have.
//
// WHAT MAKES THIS NON-VACUOUS. `fileName` is asserted on a file with and
// without an extension; `changedFiles` on two edits of one file and one of
// another, so a list that did not deduplicate, or kept the key's second half,
// fails; `typedValue` on a number field's four answers and a text field's two.
import { afterEach, describe, expect, it } from "vitest";
import { SETTINGS_STATE, changedFiles, fileName, typedValue } from "./state";
import type { Setting } from "./types";

const field = (type: string, brut: unknown): Setting =>
  ({ file: "thresholds", key: "", type, raw: brut, name: "", displayedValue: "", topic: {} }) as Setting;

afterEach(() => SETTINGS_STATE.modifs.clear());

describe("fileName", () => {
  it("adds the overlay extension, and leaves a file that has one", () => {
    expect(fileName("thresholds")).toBe("thresholds.json5");
    expect(fileName("ecosystem.config.js")).toBe("ecosystem.config.js");
  });
});

describe("changedFiles", () => {
  it("names each file the pending edits would write, once", () => {
    SETTINGS_STATE.modifs.set("thresholds:disk.minimum", 5);
    SETTINGS_STATE.modifs.set("thresholds:disk.warning", 9);
    SETTINGS_STATE.modifs.set("tracker:tracker.enabled", false);
    expect(changedFiles()).toEqual(["thresholds", "tracker"]);
  });
});

describe("typedValue", () => {
  it("gives a number field back a number, its file's value, or nothing", () => {
    expect(typedValue(field("number", 4), "12")).toBe(12);
    expect(typedValue(field("number", 4), "  ")).toBeNull();
    expect(typedValue(field("number", 4), "twelve")).toBe(4);
    expect(typedValue(field("number", 4), "0")).toBe(0);
  });

  it("gives a text field back its text, or nothing when emptied", () => {
    expect(typedValue(field("string", "a"), "b")).toBe("b");
    expect(typedValue(field("string", "a"), "")).toBeNull();
  });
});

// Journeys of 2026-12-25: a schedule was a free text, filed as pending whatever it held and refused only by the
// server at the save.
describe("a text a setting cannot hold", () => {
  const schedule = { file: "schedules", key: "schedules.jobs.search.cron", type: "schedule", raw: "40 3 * * *" } as never;

  it.each(["every day", "40 3 * *", "40 3 * * * *", "a b c d e", "40 3 * * monday"])("refuses « %s » as a schedule", async (typed) => {
    const { refusedText } = await import("./state");
    expect(refusedText(schedule, typed)).toBe("settings.field.scheduleRefused");
  });

  it.each(["40 3 * * *", " 0 */6 * * * ", "15 3,15 * * 1-5", "*/10 * * * *"])("takes « %s » as a schedule", async (typed) => {
    const { refusedText } = await import("./state");
    expect(refusedText(schedule, typed)).toBeNull();
  });

  it("refuses nothing of an emptied schedule, nor of another type's text", async () => {
    const { refusedText } = await import("./state");
    expect(refusedText(schedule, "  ")).toBeNull();
    expect(refusedText({ file: "paths", key: "paths.staging", type: "path", raw: "/x" } as never, "anything at all")).toBeNull();
  });
});

// Preprod reading of 2026-12-26: the panel checked a schedule's SHAPE only (« 61 25 * * * » was filed and worded « chaque
// jour à 25 h 61 »), and no other kind at all: -5, port 99999, a duration « -2 » all became « modifié, pas encore écrit »
// and were refused by the server at the save. Each is refused where it is typed, with the server's own bounds.
describe("a text outside what the server takes", () => {
  const schedule = { file: "schedules", key: "schedules.jobs.search.cron", type: "schedule", raw: "40 3 * * *" } as never;
  const number = (bounds: Record<string, number>) =>
    ({ file: "web", key: "web.port", type: "number", raw: 8710, ...bounds }) as never;
  const duration = { file: "tracker", key: "tracker.providers.c411.economy.min_seed_time", type: "duration", raw: "72h" } as never;

  it.each(["61 25 * * *", "60 3 * * *", "0 24 * * *", "0 0 0 * *", "0 0 32 * *", "0 0 * 13 *", "0 0 * * 8",
    "*/0 * * * *", "30-10 * * * *"])("refuses the schedule « %s », a figure out of its field's range", async (typed) => {
    const { refusedText } = await import("./state");
    expect(refusedText(schedule, typed)).toBe("settings.field.scheduleFieldOut");
  });

  it.each(["59 23 31 12 7", "0 0 1 1 0", "*/15 0-23 1,15 * 1-5", "5/10 * * * *"])(
    "takes the schedule « %s », every figure in range", async (typed) => {
      const { refusedText } = await import("./state");
      expect(refusedText(schedule, typed)).toBeNull();
    });

  it("refuses a number under the minimum the server serves, and names it", async () => {
    const { refusalOf } = await import("./state");
    expect(refusalOf(number({ minimum: 1, maximum: 65535 }), "0"))
      .toEqual({ key: "settings.field.numberBelow", values: { minimum: "1" } });
    expect(refusalOf(number({ minimum: 0 }), "-5")).toEqual({ key: "settings.field.numberBelow", values: { minimum: "0" } });
  });

  it("refuses a number over the maximum the server serves, and names it", async () => {
    const { refusalOf } = await import("./state");
    expect(refusalOf(number({ minimum: 1, maximum: 65535 }), "99999"))
      .toEqual({ key: "settings.field.numberAbove", values: { maximum: "65535" } });
  });

  it("takes a number inside its bounds, and any number where the server serves none", async () => {
    const { refusalOf } = await import("./state");
    expect(refusalOf(number({ minimum: 1, maximum: 65535 }), "8711")).toBeNull();
    expect(refusalOf(number({ minimum: 1, maximum: 65535 }), "1")).toBeNull();
    expect(refusalOf(number({}), "-3")).toBeNull();
    expect(refusalOf(number({ minimum: 1 }), " ")).toBeNull();
  });

  it.each(["-2", "72", "3.5h", "2 jours", "h"])("refuses the duration « %s »", async (typed) => {
    const { refusedText } = await import("./state");
    expect(refusedText(duration, typed)).toBe("settings.field.durationRefused");
  });

  it.each(["72h", "5d", "90m", "30s", "2w", "0h", " 72h "])("takes the duration « %s »", async (typed) => {
    const { refusedText } = await import("./state");
    expect(refusedText(duration, typed)).toBeNull();
  });
});
