// One reason is said once, and an episode nothing was taken for is never said being acquired.
import { describe, expect, it } from "vitest";
import i18next from "../i18n";
import { askLine } from "../features/acquisition/follow-vocabulary";
import { episodeInSeason, seasonStanding } from "./season-standing";

describe("a follow's asks worded alike", () => {
  it("say the reason once, with its total", async () => {
    await i18next.changeLanguage("fr");
    const counts = { foundNothing: 3, foundOthers: 3, allFiltered: 1, inconclusive: 0, notSearched: 0 };
    // What the latest search refused is another season's releases: other titles alone.
    const others = { rawCount: 4, causes: [{ cause: "title", count: 4 }], acceptedAudio: ["VF"] };

    const line = askLine(counts, others as never);

    const word = i18next.t("surfaces.ladder.foundOthers");
    expect(line?.split(word)).toHaveLength(2);
    expect(line).toBe(`${i18next.t("screens.acquisition.asks", { count: 4 })} · ${word}`);
  });
});

describe("the episodes of a season asked and not found", () => {
  it("keep their own state: nothing was taken", () => {
    const standing = seasonStanding({ aired: 10, held: 6, recovery: { foundNothing: true } });

    expect(episodeInSeason("pending", standing)).toBe("pending");
  });

  it("say « en cours » once a release is taken for the season", () => {
    const standing = seasonStanding({ aired: 10, held: 6, recovery: {} });

    expect(episodeInSeason("pending", standing)).toBe("acquiring");
  });
});
