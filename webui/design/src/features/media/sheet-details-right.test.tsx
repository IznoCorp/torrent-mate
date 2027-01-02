// A sheet's technical facts — a file's name, its providers' numbers, when its metadata were read — are advanced
// information: a guest read them all.
import { createElement, type ComponentProps } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const account = vi.hoisted(() => ({ rights: [] as string[] }));

vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({
    known: true, id: "guest", forbidden: [], holds: (right: string) => account.rights.includes(right),
    holdsAny: (rights: string[]) => rights.some((right) => account.rights.includes(right)),
  }),
}));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }) }));
vi.mock("./season-list", () => ({ SeasonList: () => null }));

const { MediaDetails } = await import("./media-details");
const { MediaLibraryFacts } = await import("./media-library-facts");

const TITLE = "The Quiet Tin Orchard";

/** The sheet's « Informations » and acts, of a film held. */
function details(over: Partial<ComponentProps<typeof MediaDetails>> = {}): string {
  const props = {
    title: TITLE, isFilm: true, owns: true, followed: false, standing: "inactive", prov: { tmdb: 424242 }, inFlight: false,
    identified: true, pauses: [], journeys: null, metadataRefreshedAt: "2026-12-01T10:00:00Z", ...over,
  } as ComponentProps<typeof MediaDetails>;
  return renderToStaticMarkup(createElement(MediaDetails, props));
}

/** The sheet's library facts, of a film held in one file. */
function libraryFacts(): string {
  const props = {
    sheet: { kind: "movie", title: TITLE, owned: true, ids: { tmdb: 424242 } }, isFilm: true, owns: true, ownershipKnown: true,
    inFlight: false, followed: false, standing: "inactive", followTitle: TITLE, seasons: [], offCatalogue: {}, own: 0, aired: 0,
    pct: null, catalog: [], title: TITLE, seasonsInFlight: false, seasonsFailed: false, failed: false, sheetInFlight: false,
    files: { isPending: false, isError: false, data: undefined },
  } as unknown as ComponentProps<typeof MediaLibraryFacts>;
  return renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(MediaLibraryFacts, props)));
}

describe("the technical facts of a sheet", () => {
  beforeEach(async () => { await i18next.changeLanguage("fr"); });

  it("are read by who holds « library.details »", () => {
    account.rights = ["library.read", "library.details"];
    expect(details()).toContain("424242");
    expect(details()).toContain('data-part="media/refreshed"');
    expect(libraryFacts()).toContain(`>${i18next.t("screens.media.file")}<`);
  });

  it("are not seen by anybody else, and no heading stands over nothing", () => {
    account.rights = ["library.read"];
    expect(details()).not.toContain("424242");
    expect(details()).not.toContain("media/refreshed");
    expect(details()).not.toContain(`>${i18next.t("screens.media.information")}<`);
    expect(libraryFacts()).not.toContain(`>${i18next.t("screens.media.file")}<`);
  });

  it("leave « Informations » to the follow of who may have one, with no wait for numbers never shown", () => {
    account.rights = ["library.read", "acquisition.request"];
    expect(details()).toContain(`>${i18next.t("screens.media.information")}<`);
    expect(details({ prov: {}, inFlight: true }).match(/data-part="key-value"/g)).toHaveLength(1);
  });
});

describe("« Relancer le suivi » on a show held", () => {
  const relaunch = `>${i18next.t("screens.media.relaunchVerb", { lng: "fr" })}<`;
  const show = { isFilm: false, prov: { tvdb: 7 } };
  beforeEach(async () => {
    await i18next.changeLanguage("fr");
    account.rights = ["library.read", "acquisition.request", "acquisition.follow"];
  });

  it("is offered while something may still come, never where the server could only refuse it", () => {
    expect(details(show).replace(/\s*</g, "<")).toContain(relaunch.slice(1));
    expect(details({ ...show, nothingToFollow: true })).not.toContain(relaunch.slice(1, -1));
  });
});
