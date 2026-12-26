// What a setting's field refuses where it is typed, each with the server's own rule.
//
// WHAT MAKES THIS NON-VACUOUS. Each of these was filed as a pending edit on the preprod (reading of 2026-12-26)
// and refused only at the save: a size ceiling of -5 or 0, a target ratio of -1, a port 80.5, the transit folder
// emptied or typed relative, a schedule on 31 February; and « 61 25 * * * », which has its five fields, was
// refused for not having them.
import { beforeEach, describe, expect, it } from "vitest";
import i18next from "../../i18n";
import { refusalOf } from "./state";
import type { Setting } from "./types";

const number = (extra: Partial<Setting>): Setting => ({ file: "f", key: "k", type: "number", raw: 1, ...extra });
const path = (extra: Partial<Setting>): Setting => ({ file: "paths", key: "paths.staging_dir", type: "path", raw: "/staging", ...extra });
const schedule: Setting = { file: "schedules", key: "schedules.jobs.search.cron", type: "schedule", raw: "40 3 * * *" };

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("a number typed in a setting's field", () => {
  it.each(["-5", "0"])("refuses %s where the value must stay strictly above 0", (typed) => {
    expect(refusalOf(number({ exclusiveMinimum: 0 }), typed))
      .toEqual({ key: "settings.field.numberNotAbove", values: { minimum: "0" } });
  });

  it("takes the smallest value above a strict bound", () => {
    expect(refusalOf(number({ exclusiveMinimum: 0 }), "0.001")).toBeNull();
  });

  it("refuses a value that reaches a strict ceiling", () => {
    expect(refusalOf(number({ exclusiveMaximum: 1 }), "1"))
      .toEqual({ key: "settings.field.numberNotBelow", values: { maximum: "1" } });
  });

  it("refuses a decimal where the setting is a whole number, and takes the whole one", () => {
    expect(refusalOf(number({ integer: true, minimum: 1, maximum: 65535 }), "80.5")).toEqual({ key: "settings.field.numberWhole" });
    expect(refusalOf(number({ integer: true, minimum: 1, maximum: 65535 }), "80")).toBeNull();
    expect(refusalOf(number({}), "80.5")).toBeNull();
  });
});

describe("a field emptied, or a path typed relative", () => {
  it("refuses to empty a setting that has no default", () => {
    expect(refusalOf(path({ required: true }), "  ")).toEqual({ key: "settings.field.required" });
    expect(refusalOf(number({ required: true }), "")).toEqual({ key: "settings.field.required" });
  });

  it("lets a setting with a default be emptied: it goes back to it", () => {
    expect(refusalOf(path({}), "")).toBeNull();
  });

  it("refuses a relative path where the path must be absolute", () => {
    expect(refusalOf(path({ absolute: true }), "relatif/dossier")).toEqual({ key: "settings.field.pathRelative" });
    expect(refusalOf(path({ absolute: true }), "~/dossier")).toEqual({ key: "settings.field.pathRelative" });
    expect(refusalOf(path({ absolute: true }), "/Volumes/Disk/transit")).toBeNull();
    expect(refusalOf(path({}), "relatif/dossier")).toBeNull();
  });
});

describe("a schedule typed in its field", () => {
  it("names the field out of its range, and the range", () => {
    expect(refusalOf(schedule, "61 25 * * *")).toEqual({
      key: "settings.field.scheduleFieldOut",
      values: { field: i18next.t("settings.field.scheduleFields.0"), typed: "61", low: "0", high: "59" },
    });
    expect(refusalOf(schedule, "40 25 * * *")?.values).toEqual(
      { field: i18next.t("settings.field.scheduleFields.1"), typed: "25", low: "0", high: "23" });
    expect(refusalOf(schedule, "*/0 3 * * *")?.key).toBe("settings.field.scheduleFieldOut");
  });

  it("keeps the five-field sentence for a text that has not five readable fields", () => {
    expect(refusalOf(schedule, "every day at three")).toEqual({ key: "settings.field.scheduleRefused" });
    expect(refusalOf(schedule, "40 3 * *")).toEqual({ key: "settings.field.scheduleRefused" });
  });

  it.each(["40 3 31 2 *", "0 0 30 2 *", "15 4 31 4,6,9,11 *"])("refuses %s, a date that never comes", (typed) => {
    expect(refusalOf(schedule, typed)).toEqual({ key: "settings.field.scheduleNever" });
  });

  it.each(["40 3 29 2 *", "40 3 31 1,2 *", "40 3 31 2 1"])("takes %s, which fires some day", (typed) => {
    expect(refusalOf(schedule, typed)).toBeNull();
  });

  it("words each refusal in the interface's language", () => {
    for (const typed of ["61 25 * * *", "40 3 31 2 *"]) {
      const refusal = refusalOf(schedule, typed)!;
      expect(i18next.exists(refusal.key)).toBe(true);
      expect(i18next.t(refusal.key, refusal.values ?? {})).not.toContain("{{");
    }
  });
});
