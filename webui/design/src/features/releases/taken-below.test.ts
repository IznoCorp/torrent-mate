// A floor raised over a show: what is already taken or held below it stays, and the save says so only when true.
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import { profileSaved } from "./quality-screen";
import { takenBelow } from "./taken-below";

const show = { ids: { tvdb: 7 } };
const card = (release: string, tvdb = 7) => ({ ids: { tvdb }, release }) as never;
const file = (resolution: string | null) => ({ tracks: resolution === null ? null : { resolution } }) as never;

describe("something of the show already below the new floor", () => {
  it("is a release taken for it, or a file the library holds", () => {
    expect(takenBelow("2160p", show, [card("Show.S02.1080p.WEB-DL")], [])).toBe(true);
    expect(takenBelow("2160p", show, [], [file("1080p")])).toBe(true);
  });

  it("is not another show's, nor one at the floor, nor one that states no resolution", () => {
    expect(takenBelow("2160p", show, [card("Other.S01.720p", 8), card("Show.S01.2160p"), card("Show.S01.WEB")],
      [file("2160p"), file(null)])).toBe(false);
    expect(takenBelow(null, show, [card("Show.S01.720p")], [file("720p")])).toBe(false);
  });

  it("is said with the save, and only then", async () => {
    await i18next.changeLanguage("fr");
    const t = i18next.t.bind(i18next);
    const said = (below: boolean) => profileSaved({ floor: "2160p" }, {}, { quality: "2160p" }, t, below);
    expect(said(true)).toContain(t("screens.profile.takenStays"));
    expect(said(false)).not.toContain(t("screens.profile.takenStays"));
  });
});
