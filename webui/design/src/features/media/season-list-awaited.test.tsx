// The seasons still being read keep their rows' room on the sheet (« Suivre » and « Supprimer » stand under them).
//
// WHAT MAKES THIS NON-VACUOUS. The list drew nothing until the seasons read answered, and its rows then pushed the
// sheet's buttons down as a finger came down on them. The sheet's catalogue names two seasons here: two rows are
// kept, and none once the read has answered with nothing.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import "../../i18n";
import { SeasonList } from "./season-list";

vi.mock("./asked-seasons", () => ({ useAskedSeasons: () => new Map() }));
vi.mock("./season-unknown", () => ({ SeasonUnknown: () => null }));
vi.mock("./season-grab", () => ({ useAskedInFlight: () => new Set(), askForSeason: vi.fn() }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true, holdsAny: () => true }) }));

const CATALOG = [{ number: 2, episodes: 8, airDate: null }, { number: 1, episodes: 8, airDate: null }];

/**
 * The list of a held show with no season read.
 *
 * @param seasonsInFlight Whether the seasons read is still out.
 * @returns The rendered markup.
 */
function markup(seasonsInFlight: boolean): string {
  return renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(SeasonList, {
    followed: false, followTitle: "Show One", title: "Show One", sheet: { kind: "show", ids: { tvdb: 1 }, seasons: CATALOG, episodes: {} },
    sheetInFlight: false, failed: false, ownershipKnown: true, seasons: [], owned: undefined, offCatalogue: {}, owns: true,
    catalog: CATALOG, seasonsInFlight,
  })));
}

describe("SeasonList while the seasons are being read", () => {
  it("keeps the room of one folded row per season the catalogue lists, and shows none", () => {
    const html = markup(true);
    expect(html).toContain('data-part="season/awaited"');
    expect(html).toContain('aria-hidden="true"');
    expect(html.match(/<summary>/g)).toHaveLength(CATALOG.length);
    expect(html).not.toContain('data-part="season"');
  });

  it("draws nothing once the read has answered with no season", () => {
    expect(markup(false)).toBe("");
  });
});
