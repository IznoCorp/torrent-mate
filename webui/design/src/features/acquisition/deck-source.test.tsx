// The line over Discover's deck naming the source it came from (row 924).
//
// WHAT MAKES THIS NON-VACUOUS. The deck is fed by the first source that answers: TMDB while Trakt refuses our key.
// The line reads the provider the SERVER says fed the deck (`SuggestionPage.source`), names it as Réglages names its
// provider, and says nothing over a deck that holds no card. Every sentence is read from the interface's strings.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import { DeckSource } from "./deck-source";

const draw = (source: string | null | undefined): string => renderToStaticMarkup(createElement(DeckSource, { source }));

describe("the deck's source line", () => {
  it("names the source the server says fed the deck, by the settings' label", () => {
    const html = draw("tmdb");

    expect(html).toContain('data-part="discover/deck-source"');
    expect(html).toContain(i18next.t("discover.deckSource", { provider: i18next.t("settings.labels.tmdb") }));
  });

  it("follows the served source, never a fixed name", () => {
    expect(draw("trakt")).toContain(i18next.t("discover.deckSource", { provider: i18next.t("settings.labels.trakt") }));
    expect(draw("trakt")).not.toContain(i18next.t("settings.labels.tmdb"));
  });

  it("says nothing over a deck no source fed", () => {
    expect(draw(null)).toBe("");
  });

  // The line came after the deck's first drawing and pushed it 45 px down (dev, 2026-12-31).
  it("keeps its room while the source is read, saying nothing yet", () => {
    const html = draw(undefined);
    expect(html).toContain("\u00a0");
    expect(html).toContain('aria-hidden="true"');
    expect(html).not.toContain("data-part");
  });

  it("names an unknown source by its own name rather than a missing key", () => {
    expect(draw("newsource")).toContain(i18next.t("discover.deckSource", { provider: "newsource" }));
  });
});
