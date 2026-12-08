// The byte counts the interface writes: a size and a rate, in decimal units.
import { afterEach, describe, expect, it } from "vitest";
import i18next from "../i18n";
import "./unit-words";
import { rateOf, sizeOf, written } from "./byte-size";

describe("sizeOf", () => {
  it("writes a size in the largest unit that keeps it at one or more", () => {
    expect(sizeOf(803859794)).toBe("804 Mo");
    expect(sizeOf(9040170236)).toBe("9,0 Go");
    expect(sizeOf(512)).toBe("512 o");
  });
});

describe("rateOf", () => {
  it("writes a rate per second, one decimal under ten", () => {
    expect(rateOf(2400000)).toBe("2,4 Mo/s");
    expect(rateOf(310000)).toBe("310 Ko/s");
  });
});

describe("in the interface's language", () => {
  afterEach(() => i18next.changeLanguage("fr"));

  it("writes the figure the English way once the interface reads English, and back", async () => {
    expect(written(1.42, 2)).toBe("1,42");
    await i18next.changeLanguage("en");
    expect(written(1.42, 2)).toBe("1.42");
    expect(sizeOf(9040170236)).toBe("9.0 GB");
    await i18next.changeLanguage("fr");
    expect(written(1.42, 2)).toBe("1,42");
  });
});
