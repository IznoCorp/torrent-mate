// The note over Découvrir: a source that refuses our key is said above the deck, whatever it holds, and the note goes
// at the first refresh that answers (row 916).
//
// It reads the outcome the server serves: no derivation from an empty list. Rendered, so what is read is the text a
// reader sees.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { momentOf } from "../../lib/clock";
import type { RecommendationSource } from "../../lib/recommendation-sources";
import { SourceNote } from "./source-note";

// WHO READS: one who may read the configuration, unless a test takes the right away.
const account = vi.hoisted(() => ({ configures: true }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => account.configures }) }));

const AT = 1_786_347_600;

/**
 * The note's markup over one source.
 *
 * @param outcome Trakt's last outcome.
 * @param deckEmpty Whether the deck holds no card.
 * @returns The markup, its apostrophes unescaped so the interface's sentences read as written.
 */
async function noteOver(outcome: RecommendationSource["outcome"], deckEmpty: boolean): Promise<string> {
  const sources: RecommendationSource[] = [
    { provider: "trakt", outcome, httpStatus: outcome === "refused" ? 403 : null, at: AT },
  ];
  // AN OLDER DECK IS TRAKT'S OWN, fed before it refused; an empty deck has no feeder (the server serves null).
  const source = deckEmpty ? null : "trakt";
  await i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(SourceNote, { sources, deckEmpty, source })).replaceAll("&#x27;", "'");
}

describe("the note over the discover deck", () => {
  it.each([true, false])("says the source refuses our key, and when it last tried (deck empty: %s)", async (empty) => {
    const html = await noteOver("refused", empty);
    const values = { provider: "Trakt", time: momentOf(AT) };

    expect(html).toContain('data-part="discover/source-refused"');
    expect(html).toContain(i18next.t("discover.sourceRefusedLead", values));
    expect(html).toContain(i18next.t("discover.sourceRefusedRest", values));
    expect(html).not.toContain(i18next.t("discover.emptyReserve"));
  });

  it("names neither the key nor where it is replaced to who may not read the configuration", async () => {
    account.configures = false;
    const html = await noteOver("refused", true);
    account.configures = true;

    expect(html).toContain(i18next.t("discover.sourceRefusedQuiet"));
    expect(html).not.toContain(i18next.t("discover.sourceRefusedLead", { provider: "Trakt" }));
  });

  it("is gone once the last refresh answered", async () => {
    expect(await noteOver("answered", true)).toBe("");
  });

  it("says an outage only over an empty deck", async () => {
    expect(await noteOver("unreachable", true)).toContain('data-part="discover/source-unreachable"');
    expect(await noteOver("unreachable", false)).toBe("");
  });

  it("says nothing of a source never asked", async () => {
    expect(await noteOver("never_asked", true)).toBe("");
  });

  describe("with a second source that answered (row 924's TMDB beside Trakt)", () => {
    /**
     * The note's markup over Trakt and TMDB.
     *
     * @param trakt Trakt's last outcome.
     * @param tmdb TMDB's last outcome.
     * @param deckEmpty Whether the deck holds no card.
     * @param source The provider the server says fed the deck, null over an empty deck.
     * @returns The markup, its apostrophes unescaped.
     */
    async function noteOverTwo(
      trakt: RecommendationSource["outcome"],
      tmdb: RecommendationSource["outcome"],
      deckEmpty: boolean,
      source: string | null = deckEmpty ? null : "tmdb",
    ): Promise<string> {
      const sources: RecommendationSource[] = [
        { provider: "trakt", outcome: trakt, httpStatus: trakt === "refused" ? 403 : null, at: AT },
        { provider: "tmdb", outcome: tmdb, httpStatus: null, at: AT },
      ];
      await i18next.changeLanguage("fr");
      return renderToStaticMarkup(createElement(SourceNote, { sources, deckEmpty, source })).replaceAll("&#x27;", "'");
    }

    it("says the refusal as a warning, and that the other source fills the deck it fed", async () => {
      const html = await noteOverTwo("refused", "answered", false, "tmdb");
      const values = { provider: "Trakt", time: momentOf(AT), others: i18next.t("settings.labels.tmdb", { defaultValue: "tmdb" }) };

      expect(html).toContain('data-part="discover/source-refused"');
      expect(html).toContain(i18next.t("discover.sourceRefusedLead", values));
      expect(html).toContain(i18next.t("discover.sourceRefusedOthers", values));
      expect(html).not.toContain(i18next.t("discover.sourceRefusedRest", values));
      expect(html).not.toContain('role="alert"');
    });

    it.each(["unreachable", "never_asked"] as const)(
      "never says « alone » when the other source gave nothing either (it is %s)",
      async (tmdb) => {
        const html = await noteOverTwo("refused", tmdb, true);
        const values = { provider: "Trakt", time: momentOf(AT), others: i18next.t("settings.labels.tmdb", { defaultValue: "tmdb" }) };

        expect(html).toContain(i18next.t("discover.sourceRefusedLead", values));
        expect(html).toContain(i18next.t("discover.sourceRefusedRestSeveral", values));
        expect(html).not.toContain(i18next.t("discover.sourceRefusedRest", values));
        expect(html).toContain('role="alert"');
      },
    );

    // THE FEEDER, NEVER « ANSWERED » (review a1 of torrent-mate#1490): TMDB answered with nothing the deck can show,
    // so the deck is still Trakt's older one, or empty; the note must not say the suggestions come from TMDB.
    it("names the deck's feeder, never a source that answered with nothing to show", async () => {
      const html = await noteOverTwo("refused", "answered", false, "trakt");
      const values = { provider: "Trakt", time: momentOf(AT), others: i18next.t("settings.labels.tmdb", { defaultValue: "tmdb" }) };

      expect(html).toContain(i18next.t("discover.sourceRefusedRestSeveral", values));
      expect(html).not.toContain(i18next.t("discover.sourceRefusedOthers", values));
      expect(html).toContain('role="alert"');
    });

    // A FEEDER THAT FAILED TOO (row 924, auditor's ruling of 2026-12-25): the deck is TMDB's older one, and TMDB
    // refused or was unreachable at the last refresh; « meanwhile the suggestions come from TMDB » promises a supply
    // that stopped. A provider is the feeder only when its own last outcome is « answered ».
    it.each(["unreachable", "refused", "never_asked"] as const)(
      "never says the suggestions come from a feeder whose own last outcome is %s",
      async (tmdb) => {
        const html = await noteOverTwo("refused", tmdb, false, "tmdb");
        const values = { provider: "Trakt", time: momentOf(AT), others: i18next.t("settings.labels.tmdb", { defaultValue: "tmdb" }) };

        expect(html).toContain(i18next.t("discover.sourceRefusedLead", values));
        expect(html).toContain(i18next.t("discover.sourceRefusedRestSeveral", values));
        expect(html).not.toContain(i18next.t("discover.sourceRefusedOthers", values));
        expect(html).toContain('role="alert"');
      },
    );

    it("says no one feeds an empty deck, though the other source answered", async () => {
      const html = await noteOverTwo("refused", "answered", true, null);
      const values = { provider: "Trakt", time: momentOf(AT), others: i18next.t("settings.labels.tmdb", { defaultValue: "tmdb" }) };

      expect(html).toContain(i18next.t("discover.sourceRefusedRestSeveral", values));
      expect(html).not.toContain(i18next.t("discover.sourceRefusedOthers", values));
    });

    // EVERY CARD REJECTED: the page holds none, yet the server still names the source its stored rows came from.
    it("says no one feeds a deck the reader emptied, though the server names its feeder", async () => {
      const html = await noteOverTwo("refused", "answered", true, "tmdb");
      const values = { provider: "Trakt", time: momentOf(AT), others: i18next.t("settings.labels.tmdb", { defaultValue: "tmdb" }) };

      expect(html).toContain(i18next.t("discover.sourceRefusedRestSeveral", values));
      expect(html).not.toContain(i18next.t("discover.sourceRefusedOthers", values));
    });

    it("says no outage of one source while another answered", async () => {
      expect(await noteOverTwo("unreachable", "answered", true)).toBe("");
    });
  });
});
