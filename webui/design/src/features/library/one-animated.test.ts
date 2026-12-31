// Anime and animated series are one for the reader (ruling 2026-12-31): one lens, one name.
import { describe, expect, it } from "vitest";
import en from "../../i18n/en.json";
import fr from "../../i18n/fr.json";
import { destinationOf } from "../../lib/addresses";
import { offeredChoices } from "../../lib/animated-series";
import { leavesOf, LENS_IDS } from "./lenses";

describe("the two animated series categories", () => {
  it("are under one lens", () => {
    expect(leavesOf("anim")).toEqual(["movies_animation", "tv_shows_animation", "anime"]);
    expect(LENS_IDS).not.toContain("anime");
  });

  it("land an address of the former lens on the merged one, which the address then says", () => {
    const landed = destinationOf("/media", "?cat=anime");
    expect(landed.dials).toEqual({ libCat: "anim" });
    expect(landed.ignored).toBe(true);
  });

  it.each([["fr", fr], ["en", en]] as const)("have one name in %s", (_language, said) => {
    for (const table of [said.settings.subjects, said.settings.structure.values.categories, said.reasons.category]) {
      expect(table.anime).toBe(table.tv_shows_animation);
    }
    expect(said.screens.library.lenses).not.toHaveProperty("anime");
  });

  it("are one choice in a settings picker, the former one offered only while it is held", () => {
    const choices = ["tv_shows", "tv_shows_animation", "anime"];
    expect(offeredChoices(choices, "tv_shows")).toEqual(["tv_shows", "tv_shows_animation"]);
    expect(offeredChoices(choices, "anime")).toEqual(choices);
  });
});
