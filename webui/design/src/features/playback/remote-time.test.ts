// The times the remote says: a length in words, and the hour a playback ends.
import { beforeEach, describe, expect, it } from "vitest";

import i18next from "../../i18n";
import { endHourOf, restOf, spokenOf } from "./remote-time";

beforeEach(async () => { await i18next.changeLanguage("fr"); });

describe("a length in words", () => {
  it("says hours and minutes, and seconds only under an hour", () => {
    expect(spokenOf(31 * 60)).toBe("31 min");
    expect(spokenOf(3600 + 12 * 60)).toBe("1 h 12 min");
    expect(spokenOf(3600 + 12 * 60 + 5)).toBe("1 h 12 min");
    expect(spokenOf(10)).toBe("10 s");
    expect(spokenOf(70)).toBe("1 min 10 s");
    expect(spokenOf(0)).toBe("0 s");
  });

  it("rounds what is left up to the minute", () => {
    expect(restOf(30 * 60 + 1)).toBe("31 min");
    expect(restOf(1800)).toBe("30 min");
  });
});

describe("the hour of the end", () => {
  it("is the instant plus what is left, on the reader's clock", () => {
    const at = new Date(2027, 0, 1, 21, 11, 0).getTime();
    expect(endHourOf(at, 31 * 60)).toBe("21 h 42");
  });
});
