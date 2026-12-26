// A search one provider did not contribute to says which, and why ([947]).
//
// WHAT MAKES THIS NON-VACUOUS. The notice is rendered from what the server serves (`degraded`), in the
// catalogue's own words. TVDB alone refusing its key was silent: TMDB's shows were listed as the whole
// answer, and a series only TVDB holds read as one that does not exist.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import i18next from "../../lib/unit-words";
import { SearchDegraded } from "./search-degraded";

const drawn = (degraded: Parameters<typeof SearchDegraded>[0]["degraded"]) =>
  renderToStaticMarkup(createElement(SearchDegraded, { degraded }));

/** A sentence as static markup writes it: its apostrophes escaped. */
const escaped = (words: string) => words.replace(/'/g, "&#x27;");

describe("the notice of a degraded search", () => {
  it("names the provider that refuses its key, and never says it does not answer", () => {
    const markup = drawn([{ provider: "tvdb", cause: "key_refused" }]);
    const refused = i18next.t("screens.add.degraded.key_refused", { provider: "TVDB" });

    // The catalogue holds the words: a missing key would be drawn, and compared, as its own name.
    expect(refused).toMatch(/^TVDB /);
    expect(markup).toContain('data-part="add/degraded"');
    expect(markup).toContain('data-cause="key_refused"');
    expect(markup).toContain(escaped(refused));
    expect(markup).not.toContain(escaped(i18next.t("screens.add.degraded.unavailable", { provider: "TVDB" })));
  });

  it("names a provider that failed otherwise as not answering", () => {
    expect(drawn([{ provider: "tmdb", cause: "unavailable" }])).toContain(
      escaped(i18next.t("screens.add.degraded.unavailable", { provider: "TMDB" })),
    );
  });

  it("draws nothing for a whole lot", () => {
    expect(drawn([])).toBe("");
    expect(drawn(undefined)).toBe("");
  });
});
