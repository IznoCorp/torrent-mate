// The sheet of a film the library holds offers « Remplacer… », which asks first (`replace-film.ts`).
//
// WHAT MAKES THIS NON-VACUOUS. The sheet of an owned film offered a rescrape and a deletion only: a better
// version could be had only by deleting the copy first, which loses the film while the new one is fetched. The
// act is drawn by the film's TMDB id (what the request sends), absent for an account that may not delete from
// the library, for a series, and for a film with no id; while the replacement runs it gives way to its card.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";
import { MediaDetails } from "./media-details";

const held = vi.hoisted(() => ({ rights: null as string[] | null }));

vi.mock("../../lib/account", () => ({
  useRights: () => ({
    holds: (right: string) => held.rights === null || held.rights.includes(right),
    holdsAny: () => true,
  }),
}));

const OWNED = {
  title: "Dune", isFilm: true, owns: true, followed: false, standing: "inactive" as const,
  prov: { tmdb: 438631 }, inFlight: false, identified: true, metadataRefreshedAt: null,
};

/** The markup of the sheet's acts, French. */
function markup(props: Parameters<typeof MediaDetails>[0]): string {
  void i18next.changeLanguage("fr");
  return renderToStaticMarkup(
    createElement(QueryClientProvider, { client: new QueryClient() }, createElement(MediaDetails, props)));
}

describe("the acts of a film the library holds", () => {
  beforeEach(() => {
    held.rights = null;
  });

  it("offers « Remplacer… » by the film's TMDB id", () => {
    const html = markup(OWNED);
    expect(html).toContain('data-replacefilm="438631"');
    expect(html).toContain(fr.screens.media.replace);
  });

  it("offers it to no account that may not delete from the library", () => {
    held.rights = ["library.rescrape"];
    expect(markup(OWNED)).not.toContain("data-replacefilm");
  });

  it("offers it to no account that may not read the provider search its act asks first", () => {
    // The act reads the film by its id (`searchProviderById`, right acquisition.request) before it asks: offered
    // on library.delete alone, the tap was answered 403 and the toast said the copy could not be read.
    held.rights = ["library.delete", "library.rescrape"];
    expect(markup(OWNED)).not.toContain("data-replacefilm");
    held.rights = ["library.delete", "acquisition.request"];
    expect(markup(OWNED)).toContain('data-replacefilm="438631"');
  });

  it("offers it for no series, and for no film without a TMDB id", () => {
    expect(markup({ ...OWNED, isFilm: false, prov: { tvdb: 403245 } })).not.toContain("data-replacefilm");
    expect(markup({ ...OWNED, prov: { imdb: "tt1160419" } })).not.toContain("data-replacefilm");
  });

  it("prints no comment of its source on the sheet of a medium nobody follows", () => {
    expect(markup({ ...OWNED, owns: false }).replace(/<[^>]*>/g, " ")).not.toMatch(/\/\/|sheet-refresh/);
  });

  it("gives way to the running acquisition's card: one replacement at a time", () => {
    const html = markup({ ...OWNED, acquiring: true, acquisitionPanel: "journey:j-1" });
    expect(html).not.toContain("data-replacefilm");
    expect(html).toContain('data-panel="journey:j-1"');
  });
});
