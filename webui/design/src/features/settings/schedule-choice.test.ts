// A schedule is chosen, not coded: what each code of the configuration reads as, and what a choice is written as.
//
// WHAT MAKES THIS NON-VACUOUS. The panel offered a text field holding « 0 1 * * 3 » (rehearsal, 2026-12-27). Every
// schedule the mocks seed must open on a choice, and a choice read then written must fire at the same moments.
import { describe, expect, it } from "vitest";
import SETTINGS from "../../mocks/seeds/settings.json";
import { scheduleInWords, validSchedule } from "../../lib/setting-words";
import { INTERVALS, choiceAs, choiceOf, codeOf } from "./schedule-choice";

const SEEDED = (SETTINGS as { settings: { type: string; raw: unknown }[] }[])
  .flatMap((topic) => topic.settings).filter((setting) => setting.type === "schedule").map((setting) => String(setting.raw));

describe("the choice a code stands for", () => {
  it("reads every schedule the application sets", () => {
    expect(SEEDED.length).toBeGreaterThan(0);
    for (const code of SEEDED) {
      const choice = choiceOf(code);
      expect(choice, code).not.toBeNull();
      expect(scheduleInWords(codeOf(choice!)), code).toBe(scheduleInWords(code));
    }
  });

  it("names the interval, the day and the time", () => {
    expect(choiceOf("15 * * * *")).toEqual({ kind: "hours", every: 1, time: "00:15" });
    expect(choiceOf("10 3,15 * * *")).toEqual({ kind: "hours", every: 12, time: "03:10" });
    expect(choiceOf("0 */6 * * *")).toEqual({ kind: "hours", every: 6, time: "00:00" });
    expect(choiceOf("30 5 * * *")).toEqual({ kind: "day", time: "05:30" });
    expect(choiceOf("0 1 * * 3")).toEqual({ kind: "week", weekday: 3, time: "01:00" });
    expect(choiceOf("0 1 * * 7")).toEqual({ kind: "week", weekday: 0, time: "01:00" });
  });

  it("leaves to the code what no choice says", () => {
    for (const code of ["*/5 * * * *", "0 3 1 * *", "0 3 * * 1-5", "0 3,4 * * *", "0 */5 * * *", "61 25 * * *", "nothing"])
      expect(choiceOf(code), code).toBeNull();
  });
});

describe("the code a choice is written as", () => {
  it("is one the scheduler takes, at every interval and from any hour", () => {
    for (const every of INTERVALS) {
      const code = codeOf({ kind: "hours", every, time: "13:45" });
      expect(validSchedule(code), code).toBe(true);
      expect(choiceOf(code)).toMatchObject({ kind: "hours", every });
    }
    expect(codeOf({ kind: "hours", every: 6, time: "13:45" })).toBe("45 1,7,13,19 * * *");
    expect(codeOf({ kind: "week", weekday: 0, time: "04:30" })).toBe("30 4 * * 0");
  });

  it("is none while no time is chosen", () => {
    expect(codeOf({ kind: "day", time: "" })).toBe("");
  });

  it("keeps the time when the frequency changes", () => {
    expect(choiceAs("week", { kind: "day", time: "05:30" })).toEqual({ kind: "week", weekday: 1, time: "05:30" });
    expect(choiceAs("day", null)).toEqual({ kind: "day", time: "03:00" });
  });
});
