// A torrent grabbed here then kept for seeding only (`seedOnly`, row 866): its mark and its panel's « Origine »
// say it is kept for seeding and will not be filed — never « Cross-seed d'un torrent déjà présent ».
//
// WHAT MAKES THIS NON-VACUOUS. The mark and the panel line are read off the RENDERED card and the panel's facts: a
// `seedOnly` entry still drawn as a cross-seed, or whose panel says only the short mark, fails here.
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import "../../lib/unit-words";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import { factsOf } from "./panel-torrent";
import type { Download } from "./queries";
import { ORIGIN_MARK, torrentItemMarkup } from "./torrent-card";

const [seeded] = DOWNLOADS as unknown as Download[];
const kept: Download = { ...seeded, provenance: "seedOnly", crossSeed: null };

describe("a torrent kept for seeding only", () => {
  it.each(["fr", "en"])("wears its own mark, never the cross-seed's (%s)", async (lang) => {
    await i18next.changeLanguage(lang);
    const markup = torrentItemMarkup(kept, undefined, false, () => undefined);
    expect(markup).toContain(`data-origin="${ORIGIN_MARK.seedOnly.value}"`);
    expect(markup).toContain(i18next.t("screens.torrents.seedOnly"));
    expect(markup).not.toContain(i18next.t("screens.torrents.crossSeed"));
  });

  it.each(["fr", "en"])("says in its panel's « Origine » that it will not be filed (%s)", async (lang) => {
    await i18next.changeLanguage(lang);
    const origin = factsOf(kept, undefined).find((line) => line.c === i18next.t("screens.torrents.panel.origin"));
    expect(origin?.v).toBe(i18next.t("screens.torrents.seedOnlyLine"));
    expect(factsOf(seeded, undefined).find((line) => line.c === origin?.c)?.v).toBe(i18next.t(`screens.torrents.${ORIGIN_MARK[seeded.provenance].word}`));
  });
});
