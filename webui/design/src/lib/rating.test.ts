// A provider's average is written with one decimal (preprod reading of 2026-12-26: the media sheet read « 7,788 sur
// TMDB », the raw float with its dot swapped).
import { describe, expect, it } from "vitest";
import i18next from "../i18n";
import { ratingOf } from "./byte-size";

describe("a provider's rating as the interface writes it", () => {
  it("keeps one decimal, in the interface's language", async () => {
    await i18next.changeLanguage("fr");
    expect(ratingOf(7.788)).toBe("7,8");
    expect(ratingOf(6.302)).toBe("6,3");
    expect(ratingOf(7)).toBe("7,0");
    await i18next.changeLanguage("en");
    expect(ratingOf(7.788)).toBe("7.8");
    await i18next.changeLanguage("fr");
  });
});
