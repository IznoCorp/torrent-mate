// The film sheet says the release taken was freeleech (the film journey): `Download.freeleech` served it and the
// sheet read no download.
//
// WHAT MAKES THIS NON-VACUOUS. The reading is asked of entries of two films and of a series; the row is read in
// the RENDERED block, for a film owned and for one still on its way, and is absent where nothing says.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import { DOWNLOADS_KEY } from "../../lib/query-keys";
import { freeleechOfFilm, saidOfRelease, useReleaseFreeleech } from "./release-freeleech";
import { MediaLibraryFacts } from "./media-library-facts";

// WHO READS ADVANCED INFORMATION: a file's name is.
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));
vi.mock("./season-list", () => ({ SeasonList: () => null }));

type Props = Parameters<typeof MediaLibraryFacts>[0];

const FILM: Props = {
  sheet: { kind: "movie", title: "Nosferatu", year: 1922, owned: true, ids: { tmdb: 653 } } as unknown as Props["sheet"],
  isFilm: true, owns: true, ownershipKnown: true, inFlight: false, followed: false, standing: "off" as Props["standing"],
  followTitle: "Nosferatu", seasons: [], owned: undefined, offCatalogue: {}, own: 0, aired: 0, pct: null, catalog: [],
  title: "Nosferatu", seasonsInFlight: false, seasonsFailed: false, failed: false, sheetInFlight: false,
  files: undefined,
};

/** The words a block draws, tags out. */
const words = (props: Props): string =>
  renderToStaticMarkup(createElement(MediaLibraryFacts, props)).replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");

const ENTRIES = [
  { kind: "movie", ids: { tmdb: 111 }, freeleech: false },
  { kind: "episode", ids: { tmdb: 653 }, freeleech: false },
  { kind: "movie", ids: { tmdb: 653 }, freeleech: null },
  { kind: "movie", ids: { tmdb: 653 }, freeleech: true },
] as Parameters<typeof freeleechOfFilm>[0];

describe("what the tracker stated of a film's release", () => {
  it("is read on the film's own entry, never a namesake's nor a series'", () => {
    expect(freeleechOfFilm(ENTRIES, { tmdb: 653 })).toBe(true);
    expect(freeleechOfFilm(ENTRIES, { tmdb: 111 })).toBe(false);
  });

  it("is unknown where no entry of the film says", () => {
    expect(freeleechOfFilm(ENTRIES, { tmdb: 999 })).toBeNull();
    expect(freeleechOfFilm(undefined, { tmdb: 653 })).toBeNull();
  });
});

/** What the sheet of a film says of its release, over one answer of the downloads. */
function saidOver(answer: object, taken: boolean) {
  const client = new QueryClient();
  client.setQueryData(DOWNLOADS_KEY, answer);
  let said: unknown;
  const Reader = () => {
    said = saidOfRelease(useReleaseFreeleech({ tmdb: 653 }, true), taken);
    return null;
  };
  renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(Reader)));
  return said;
}

describe("a client that does not answer", () => {
  const silent = { clientAvailable: false, clientOff: false, downloads: [] };

  it("leaves the line of a film held or on its way, unread, and gives none to a film never taken", () => {
    expect(saidOver(silent, true)).toBe("unread");
    expect(saidOver(silent, false)).toBeNull();
  });

  it("is not one switched off, which has nothing to say", () => {
    expect(saidOver({ ...silent, clientOff: true }, true)).toBeNull();
  });
});

describe("the film sheet's library block", () => {
  it("says the release was taken freeleech, on a film owned", () => {
    const said = words({ ...FILM, releaseFreeleech: true });

    expect(said).toContain(i18next.t("screens.media.releaseFreeleech"));
    expect(said).toContain(i18next.t("screens.media.releaseFreeleechYes"));
  });

  it("says it was counted, on a film still on its way", () => {
    const said = words({ ...FILM, owns: false, acquiring: true, releaseFreeleech: false });

    expect(said).toContain(i18next.t("screens.media.releaseFreeleech"));
    expect(said).toContain(i18next.t("screens.media.releaseFreeleechNo"));
  });

  it("says nothing where nothing is known", () => {
    expect(words(FILM)).not.toContain(i18next.t("screens.media.releaseFreeleech"));
  });
});
