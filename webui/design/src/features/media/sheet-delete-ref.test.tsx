// The media sheet's « Supprimer de la médiathèque » sends the reference its own address names (row 718).
//
// WHAT MAKES THIS NON-VACUOUS. The real sheet actions are rendered for two media of one title, each by its own
// address: each button carries its own reference, never the other's nor the title alone.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import "../../lib/unit-words";

vi.mock("../../lib/engine-drawing", () => ({
  useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }),
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ known: true, holds: () => true, holdsAny: () => true }),
}));

const TITLE = "Invented Film (2031)";

/** The `data-*` attributes of the sheet's delete button, for a medium the sheet is addressed by. */
async function deleteButtonOf(prov: Record<string, string>): Promise<Record<string, string> | null> {
  const { MediaDetails } = await import("./media-details");
  const html = renderToStaticMarkup(createElement(MediaDetails, {
    title: TITLE, isFilm: true, owns: true, followed: false, standing: "inactive", prov,
    inFlight: false, identified: true, metadataRefreshedAt: null,
  }));
  const button = /<button[^>]*data-del="[^"]*"[^>]*>/.exec(html)?.[0];
  if (button === undefined) return null;
  return Object.fromEntries([...button.matchAll(/data-([a-z-]+)="([^"]*)"/g)].map(([, name, value]) => [name, value]));
}

describe("the media sheet's deletion", () => {
  it("sends the reference its own address names, for each of two media of one title", async () => {
    expect((await deleteButtonOf({ tmdb: "9101" }))?.["del-ref"]).toBe("tmdb:9101");
    expect((await deleteButtonOf({ tmdb: "9202" }))?.["del-ref"]).toBe("tmdb:9202");
  });
});

/** The `data-*` attributes of the sheet's « Re-scraper » button, for a medium the sheet is addressed by. */
async function rescrapeButtonOf(prov: Record<string, string>): Promise<Record<string, string> | null> {
  const { MediaDetails } = await import("./media-details");
  const html = renderToStaticMarkup(createElement(MediaDetails, {
    title: TITLE, isFilm: true, owns: true, followed: false, standing: "inactive", prov,
    inFlight: false, identified: true, metadataRefreshedAt: null,
  }));
  const button = /<button[^>]*data-rescrape="[^"]*"[^>]*>/.exec(html)?.[0];
  if (button === undefined) return null;
  return Object.fromEntries([...button.matchAll(/data-([a-z-]+)="([^"]*)"/g)].map(([, name, value]) => [name, value]));
}

describe("the media sheet's « Re-scraper » (rows 736, 643)", () => {
  it("names the medium by the identity its own address carries, for each of two media of one title", async () => {
    const first = await rescrapeButtonOf({ tmdb: "9101" });
    const second = await rescrapeButtonOf({ tmdb: "9202" });

    expect([first?.provider, first?.["provider-id"], first?.kind]).toEqual(["tmdb", "9101", "movie"]);
    expect([second?.provider, second?.["provider-id"], second?.kind]).toEqual(["tmdb", "9202", "movie"]);
  });
});
