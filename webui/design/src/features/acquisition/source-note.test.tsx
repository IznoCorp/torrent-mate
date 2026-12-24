// The note over Découvrir: a source that refuses our key is said above the deck, whatever it holds, and the note goes
// at the first refresh that answers (row 916).
//
// It reads the outcome the server serves: no derivation from an empty list. Rendered, so what is read is the text a
// reader sees.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import { momentOf } from "../../lib/clock";
import type { RecommendationSource } from "../../lib/recommendation-sources";
import { SourceNote } from "./source-note";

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
  await i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(SourceNote, { sources, deckEmpty })).replaceAll("&#x27;", "'");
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
});
