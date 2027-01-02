// The clock's two answers: the real date before the boot freezes it, the frozen
// day after; and the moment a « since » names.
//
// WHAT MAKES THIS NON-VACUOUS. The first answer is asserted against the real
// date computed here, and the frozen day chosen is one the real date can never
// be (a day in the past), so a clock that ignored the freeze, or one that
// ignored the real date, fails one of the two.
import i18next from "i18next";
import { afterEach, describe, expect, it, vi } from "vitest";
import "./unit-words";
import { dateLabel, dayOf, dayStampOf, freezeClock, hourAndMinute, momentOf, runningSince, timeOfDay, today } from "./clock";

describe("today", () => {
  it("answers the real date until the boot freezes it, then the frozen day", () => {
    vi.useFakeTimers();
    // HALF PAST MIDNIGHT IN PARIS, still the day before in UTC: an episode of the day read as not aired.
    vi.setSystemTime(new Date(2026, 11, 31, 0, 30));
    expect(today()).toBe("2026-12-31");
    vi.setSystemTime(new Date(2026, 11, 31, 23, 30));
    expect(today()).toBe("2026-12-31");
    vi.useRealTimers();
    freezeClock("2026-08-10");
    expect(today()).toBe("2026-08-10");
  });
});

describe("momentOf", () => {
  // Read on 1 October 2026 at noon; one instant that morning, one on 12 September.
  const NOW = new Date(2026, 9, 1, 12, 0);
  const THIS_MORNING = new Date(2026, 9, 1, 9, 5).getTime() / 1000;
  const WEEKS_AGO = new Date(2026, 8, 12, 2, 0).getTime() / 1000;

  it("says the time alone on the day it is read", () => {
    expect(momentOf(THIS_MORNING, NOW)).toBe(timeOfDay(THIS_MORNING));
  });

  it("says the day, then the time, before it — never a bare hour a past day shares (M4)", () => {
    // french-ok: the rendered moment the test asserts, from fr.json's words
    expect(momentOf(WEEKS_AGO, NOW)).toBe("le 12 septembre à 2\u00a0h\u00a000");
  });
});

describe("the first of a month", () => {
  afterEach(() => i18next.changeLanguage("fr"));

  it("is « 1er » in French, its month long or short, and a number in English", async () => {
    const first = new Date(2027, 0, 1, 9).getTime() / 1000;
    expect([dayOf(first), dateLabel("2027-01-01"), dateLabel("2027-01-21")]).toEqual(["1er janvier", "1er janv. 2027", "21 janv. 2027"]); // french-ok: the rendered dates
    await i18next.changeLanguage("en");
    expect([dayOf(first), dateLabel("2027-01-01")]).toEqual(["January 1", "1 Jan 2027"]);
  });
});

describe("dayStampOf", () => {
  // The day the mock layer freezes; one instant that morning, one the evening before, one weeks before.
  const MORNING = new Date(2026, 7, 10, 6, 16).getTime() / 1000;
  const EVENING_BEFORE = new Date(2026, 7, 9, 22, 51).getTime() / 1000;
  const WEEKS_BEFORE = new Date(2026, 6, 15, 14, 52).getTime() / 1000;

  it("names today and yesterday, and dates an older day — the words the decisions showed (K4b-G3)", () => {
    freezeClock("2026-08-10");
    // french-ok: the rendered moments the test asserts, from fr.json's words
    expect([dayStampOf(MORNING), dayStampOf(EVENING_BEFORE), dayStampOf(WEEKS_BEFORE)])
      .toEqual(["aujourd'hui, 6\u00a0h\u00a016", "hier, 22\u00a0h\u00a051", "15 juillet, 14\u00a0h\u00a052"]); // french-ok: rendered copy
  });
});

describe("dayStampOf, on the real clock", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.resetModules();
    vi.unstubAllEnvs();
  });

  // REGRESSION (review of torrent-mate#963, finding 5): unfrozen, the day an instant falls on is
  // the reader's local day, and so must be the today it is compared with — never the UTC date.
  // Read at 00:30 in Paris on 11 August (22:30 UTC on the 10th): 00:15 that night is today, and
  // 23:00 the evening before is yesterday.
  it("names today and yesterday by the reader's local day, across midnight UTC/Paris", async () => {
    vi.stubEnv("TZ", "Europe/Paris");
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-08-10T22:30:00Z"));
    vi.resetModules();
    const thawed = await import("./clock");
    const JUST_AFTER_MIDNIGHT = Date.parse("2026-08-10T22:15:00Z") / 1000;
    const LATE_EVENING_BEFORE = Date.parse("2026-08-10T21:00:00Z") / 1000;
    // french-ok: the rendered moments the test asserts, from fr.json's words
    expect([thawed.dayStampOf(JUST_AFTER_MIDNIGHT), thawed.dayStampOf(LATE_EVENING_BEFORE)])
      .toEqual(["aujourd'hui, 0\u00a0h\u00a015", "hier, 23\u00a0h\u00a000"]); // french-ok: rendered copy
  });
});

describe("runningSince", () => {
  const STARTED = 1_786_327_560;
  const MINUTE_MS = 60_000;
  const at = (minutes: number) => (STARTED * 1000) + minutes * MINUTE_MS;

  it("counts the minutes since the rung began, relative to now, never a dated stamp", () => {
    expect([runningSince(STARTED, at(0.5)), runningSince(STARTED, at(4)), runningSince(STARTED, at(175))]).toEqual([
      i18next.t("surfaces.ladder.nowJustNow"),
      i18next.t("surfaces.ladder.nowSince", { count: 4 }),
      i18next.t("surfaces.ladder.nowSinceHours", { hours: 2, minutes: "55" }),
    ]);
  });
});

describe("momentOf, in English", () => {
  afterEach(() => i18next.changeLanguage("fr"));

  it("reads after « since » without a second preposition", async () => {
    await i18next.changeLanguage("en");
    const since = i18next.t("screens.system.since", { time: momentOf(new Date(2026, 7, 10, 9, 36).getTime() / 1000, new Date(2026, 9, 1)) });
    expect(since).toBe("since August 10 at 09:36");
  });
});

describe("an hour", () => {
  it("is written one way in French, with no zero before it, and as English writes it", async () => {
    expect([hourAndMinute(3, 40), hourAndMinute(15, 5)]).toEqual(["3 h 40", "15 h 05"]); // french-ok: the app's rendered output
    await i18next.changeLanguage("en");
    expect(hourAndMinute(3, 40)).toBe("03:40");
    await i18next.changeLanguage("fr");
  });
});
