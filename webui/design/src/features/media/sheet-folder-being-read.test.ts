// A sheet whose folder is still being read: it came without waiting for it (« Les Simpson » took 44 s, 2026-12-30), says
// so on a row of its own, and is asked again until it knows what the folder lacks.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider, type QueryObserverOptions } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";

const asked: { options: QueryObserverOptions | null } = { options: null };
vi.mock("@tanstack/react-query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-query")>()),
  useQuery: (options: QueryObserverOptions) => {
    asked.options = options;
    return {};
  },
}));
vi.mock("./season-list", () => ({ SeasonList: () => null }));

describe("a sheet whose folder is still being read", () => {
  beforeEach(() => void i18next.changeLanguage("fr"));

  it("is asked again every few seconds until it has been read, and no more after", async () => {
    // The library polls in a window alone: what it is told is read here.
    const { useMediaSheet } = await import("./queries");
    renderToStaticMarkup(createElement(() => {
      useMediaSheet("tvdb", "1", "show");
      return null;
    }));
    const again = asked.options!.refetchInterval as (query: unknown) => number | false;
    expect(again({ state: { data: { folderBeingRead: true } } })).toBe(4_000);
    expect(again({ state: { data: {} } })).toBe(false);
    expect(again({ state: {} })).toBe(false);
  });

  it("says so among what the library holds, and nothing once read", async () => {
    const { MediaLibraryFacts } = await import("./media-library-facts");
    const text = (folderBeingRead?: boolean): string => renderToStaticMarkup(createElement(
      QueryClientProvider, { client: new QueryClient() }, createElement(MediaLibraryFacts, {
        sheet: { kind: "show", title: "Harbour Lights", owned: true, folderBeingRead } as never,
        isFilm: false, owns: true, ownershipKnown: true, inFlight: false, followed: false, standing: "off" as never,
        followTitle: "Harbour Lights", seasons: [], owned: {}, offCatalogue: {}, own: 1, aired: 1, pct: 100, catalog: [],
        title: "Harbour Lights", seasonsInFlight: false, seasonsFailed: false, failed: false, sheetInFlight: false,
        files: undefined,
      } as never))).replace(/<[^>]*>/g, "|").replace(/\|+/g, "|");
    expect(text(true)).toContain(`|${fr.screens.media.folder}|${fr.screens.media.folderBeingRead}|`);
    expect(text()).not.toContain(fr.screens.media.folderBeingRead);
  });

  it("claims no missing trailer: the folder may hold one, and nobody knows yet", async () => {
    const { MediaHero } = await import("./media-hero");
    const text = (folderBeingRead?: boolean): string => renderToStaticMarkup(createElement(MediaHero, {
      title: "Harbour Lights", sheet: { kind: "show", owned: true, folderBeingRead } as never, isFilm: false,
      backdrop: null, poster: null, trailer: null, inFlight: false, failed: false,
    }));
    expect(text(true)).toContain(fr.screens.media.trailerBeingRead);
    expect(text(true)).not.toContain(fr.screens.media.noTrailer);
    expect(text()).toContain(fr.screens.media.noTrailer);
  });
});
