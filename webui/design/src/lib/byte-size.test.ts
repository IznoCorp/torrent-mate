// The byte counts the interface writes: a size and a rate, in binary units named as such.
import { afterEach, describe, expect, it } from "vitest";
import i18next from "../i18n";
import "./unit-words";
import { rateOf, sizeOf, written } from "./byte-size";

describe("sizeOf", () => {
  it("writes a size in the largest unit that keeps it at one or more", () => {
    expect(sizeOf(803859794)).toBe("767 Mio");
    expect(sizeOf(9040170236)).toBe("8,4 Gio");
    expect(sizeOf(512)).toBe("512 o");
  });

  it("counts in 1024s and names the binary unit, as the trackers' volumes do", () => {
    // Preprod reading, 2026-12-26: a torrent of 3 090 981 016 bytes read « 3,1 Go » beside volumes in « Tio ».
    expect(sizeOf(3090981016)).toBe("2,9 Gio");
    expect(sizeOf(43252170547)).toBe("40 Gio");
    expect(sizeOf(1024 ** 4 * 1.5)).toBe("1,5 Tio");
    expect(sizeOf(1024 ** 3 - 1)).toBe("1,0 Gio");
  });
});

describe("rateOf", () => {
  it("writes a rate per second, one decimal under ten", () => {
    expect(rateOf(2400000)).toBe("2,3 Mio/s");
    expect(rateOf(310000)).toBe("303 Kio/s");
  });
});

describe("in the interface's language", () => {
  afterEach(() => i18next.changeLanguage("fr"));

  it("writes the figure the English way once the interface reads English, and back", async () => {
    expect(written(1.42, 2)).toBe("1,42");
    await i18next.changeLanguage("en");
    expect(written(1.42, 2)).toBe("1.42");
    expect(sizeOf(9040170236)).toBe("8.4 GiB");
    await i18next.changeLanguage("fr");
    expect(written(1.42, 2)).toBe("1,42");
  });
});
