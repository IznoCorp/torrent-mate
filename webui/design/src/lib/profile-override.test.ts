// What one acquisition changes in the quality profile holds only what was changed.
//
// WHAT MAKES THIS NON-VACUOUS. A choice taken back that stayed as a value would freeze the profile of the day on one
// title; a preference left on a value no longer kept would put first what the search refuses.
import { beforeAll, describe, expect, it } from "vitest";
import i18next from "../i18n";
import { keepOnly, overrideWords, prefer, restricts, sameOverride } from "./profile-override";

describe("what a title changes in the profile", () => {
  beforeAll(async () => void (await i18next.changeLanguage("fr")));

  it("goes back to nothing when every choice is taken back", () => {
    const changed = prefer(keepOnly({}, "sources", ["BluRay"]), "resolution", "1080p");
    expect(changed).toEqual({ sources: ["BluRay"], prefers: { resolution: "1080p" } });
    expect(prefer(keepOnly(changed, "sources", []), "resolution", null)).toEqual({});
  });

  it("is the same whatever the order it was ticked in", () => {
    const [one, other] = [["WEB-DL", "BluRay"], ["BluRay", "WEB-DL"]].map((values) => keepOnly({}, "sources", values));
    expect(one).toEqual(other);
    expect(sameOverride({ sources: ["WEB-DL", "BluRay"] }, { sources: ["BluRay", "WEB-DL"] })).toBe(true);
    expect(sameOverride({ sources: ["BluRay"] }, {})).toBe(false);
    expect(sameOverride({ prefers: { source: "BluRay" } }, { sources: ["BluRay"] })).toBe(false);
  });

  it("no longer puts first a value it does not keep", () => {
    const first = prefer({}, "source", "HDTV");
    expect(keepOnly(first, "sources", ["BluRay"])).toEqual({ sources: ["BluRay"] });
    expect(keepOnly(first, "sources", ["HDTV", "BluRay"]).prefers).toEqual({ source: "HDTV" });
  });

  it("says each change, and nothing where there is none", () => {
    // french-ok: screens.profile.only and .first
    expect(overrideWords({ codecs: ["x265", "AV1"], prefers: { language: "VFF" } }, i18next.t)).toBe("x265, AV1 seulement · VFF d'abord");
    expect(overrideWords({}, i18next.t)).toBe("");
    expect(overrideWords(undefined, i18next.t)).toBe("");
  });

  it("refuses something only where it keeps to something", () => {
    expect(restricts({ tracks: ["VFF"] })).toBe(true);
    expect(restricts({ prefers: { codec: "x264" } })).toBe(false);
  });
});
