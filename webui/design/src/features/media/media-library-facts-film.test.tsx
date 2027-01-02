// The « Fichier » row of a film's sheet states the file the library holds (row 532, D12).
//
// WHAT MAKES THIS NON-VACUOUS. The row was built from the title —
// `Nosferatu.1922.MULTi.1080p.mkv` — while the file on the disk is `Nosferatu.mkv`: a maquette
// placeholder that survived the wiring. The words are read from the rendered row, over the
// answers the files read can give: a name, a wait, a failure, no file at all.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";
import { MediaLibraryFacts } from "./media-library-facts";

// THE SEASON LIST is not under test and reads its own stores.
// WHO READS ADVANCED INFORMATION: a file's name is.
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));
vi.mock("./season-list", () => ({ SeasonList: () => null }));

type Props = Parameters<typeof MediaLibraryFacts>[0];

/** What a files read reports, as the query hook does. */
type FilesRead = NonNullable<Props["files"]>;

const FILM: Props = {
  sheet: { kind: "movie", title: "Nosferatu", year: 1922, owned: true, ids: { tmdb: 653 } } as unknown as Props["sheet"],
  isFilm: true, owns: true, ownershipKnown: true, inFlight: false, followed: false, standing: "off" as Props["standing"],
  followTitle: "Nosferatu", seasons: [], owned: undefined, offCatalogue: {}, own: 0, aired: 0, pct: null, catalog: [],
  title: "Nosferatu", seasonsInFlight: false, seasonsFailed: false, failed: false, sheetInFlight: false,
  files: undefined,
};

/**
 * The text of a sheet's library facts over one files read, its cells apart.
 *
 * @param files What the files read reports.
 * @param of What differs from the film.
 * @returns The text.
 */
function rowsOf(files: FilesRead, of: Partial<Props> = {}): string {
  void i18next.changeLanguage("fr");
  const html = renderToStaticMarkup(
    createElement(
      QueryClientProvider,
      { client: new QueryClient() },
      createElement(MediaLibraryFacts, { ...FILM, ...of, files }),
    ),
  );
  return html.replace(/<[^>]*>/g, "|").replace(/\|+/g, "|");
}

/**
 * The text of one row of a sheet over one files read, a film's « Fichier » by default.
 *
 * @param files What the files read reports.
 * @param label The row's label.
 * @param of What differs from the film.
 * @returns The row's value.
 */
function fileRow(files: FilesRead, label = fr.screens.media.file, of: Partial<Props> = {}): string {
  const text = rowsOf(files, of);
  const at = text.indexOf(`|${label}|`);
  return text.slice(at + label.length + 2).split("|")[0];
}

/** A files read that has landed. */
const landed = (videos: { name: string; sizeBytes: number; tracks?: unknown }[]): FilesRead =>
  ({ isPending: false, isError: false, data: { videos, trailerFiles: 0, trailerBytes: 0, sideFiles: 4, sideBytes: 335, unread: 0, unplacedSubtitles: [], unplacedVideos: [] } }) as unknown as FilesRead;

describe("the videos that count as no episode", () => {
  const show = { isFilm: false, seasons: [[1, 2, 0]] as unknown as Props["seasons"] };
  const label = fr.screens.media.uncountedVideos.label;
  const read = (videos: { name: string; sizeBytes: number }[], unplacedVideos: string[]) => {
    const files = landed(videos);
    return { ...files, data: { ...files.data, unplacedVideos } } as FilesRead;
  };

  it("says how many bear no episode and how many are empty, a file once", () => {
    const videos = [{ name: "JEUX.avi", sizeBytes: 9 }, { name: "S02E03.avi", sizeBytes: 0 }, { name: "x.avi", sizeBytes: 0 }];
    expect(fileRow(read(videos, ["JEUX.avi", "x.avi"]), label, show)).toBe("1 sans épisode reconnu, 2 vides"); // french-ok: the row's words
  });

  it("draws no row when every video is an episode", () => {
    expect(rowsOf(read([{ name: "S01E01.mkv", sizeBytes: 9 }], []), show)).not.toContain(label);
  });

  it("says of a film that its file is empty", () => {
    expect(fileRow(read([{ name: "Nosferatu.mkv", sizeBytes: 0 }], []), label)).toBe("1 vide"); // french-ok: the row's words
  });
});

describe("a film's « Fichier » row", () => {
  it("states the name the library holds, never one composed from the title", () => {
    const shown = fileRow(landed([{ name: "Nosferatu.mkv", sizeBytes: 9_523_537_062 }]));
    expect(shown).toBe("Nosferatu.mkv");
    expect(shown).not.toMatch(/MULTi|1080p/);
  });

  it("states every video when the film holds several", () => {
    const shown = fileRow(landed([{ name: "A.mkv", sizeBytes: 1 }, { name: "B.mkv", sizeBytes: 2 }]));
    expect(shown).toContain("A.mkv");
    expect(shown).toContain("B.mkv");
  });

  it("waits while the read is out, and says nothing it does not know", () => {
    const shown = fileRow({ isPending: true, isError: false, data: undefined } as unknown as FilesRead);
    expect(shown).not.toMatch(/\.mkv/);
  });

  it("says the file was not read after a failure, never a name", () => {
    const shown = fileRow({ isPending: false, isError: true, data: undefined } as unknown as FilesRead);
    expect(shown).toBe(fr.screens.media.unread);
  });

  it("says the file is unread when the folder could not be measured", () => {
    const shown = fileRow({ isPending: false, isError: false, data: { videos: [], trailerFiles: 0, trailerBytes: 0, sideFiles: 0, sideBytes: 0, unread: 1, unplacedSubtitles: [] } } as unknown as FilesRead);
    expect(shown).toBe(fr.screens.media.unread);
  });

  it("states the image, the audio and the subtitles the file holds, and that they are not read when they are not", () => {
    const tracks = {
      resolution: "1080p", codec: "x264", audio: [{ language: "fr", codec: "AC3", channels: 6, atmos: false }],
      subtitles: [{ language: "fr", forced: false, external: true }],
    };
    const rows = fr.screens.media.tracks;
    const read = landed([{ name: "Casino.mkv", sizeBytes: 1, tracks }]);
    expect([rows.image, rows.audio, rows.subtitles].map((label) => fileRow(read, label)))
      .toEqual(["1080p · x264", "français (AC3 5.1)", "français (fichier à part)"]);
    const unread = landed([{ name: "Casino.mkv", sizeBytes: 1, tracks: null }]);
    expect(fileRow(unread, rows.audio)).toBe(fr.screens.media.unread);
  });
});

describe("what a held medium's folder lacks", () => {
  /**
   * The text of a film's library block.
   *
   * @param lacks What its sheet serves.
   * @param owed What it is still asked for.
   * @returns The words.
   */
  function said(lacks: unknown[] | undefined, owed: unknown[] = []): string {
    void i18next.changeLanguage("fr");
    const sheet = { ...FILM.sheet, ...(lacks === undefined ? {} : { lacks }), owed } as unknown as Props["sheet"];
    return renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() },
      createElement(MediaLibraryFacts, { ...FILM, sheet, files: landed([]) }))).replace(/<[^>]*>/g, "|").replace(/&#x27;/g, "'");
  }

  it("is a line of its own, and what stands in for want of better another", () => {
    const shown = said([
      { code: "step.scrape.image_missing", params: { name: "Nosferatu", part: "landscape" } },
      { code: "step.scrape.image_stand_in", params: { name: "Nosferatu", part: "poster" } },
    ]).replace(/\|+/g, "|");

    expect(shown).toContain(`|${fr.screens.media.lacks}|${fr.surfaces.card.lacks.part.landscape}|`);
    expect(shown).toContain(`|${fr.screens.media.standsIn}|${fr.surfaces.card.lacks.part.poster}|`);
  });

  it("says when an image is asked for again, and leaves the trailer to the top of the sheet", () => {
    const shown = said(undefined, [
      { kind: "poster", cause: "none_found", nextTryAt: null },
      { kind: "trailer", cause: "none_found", nextTryAt: null },
    ]);

    expect(shown).toContain(fr.owed.poster.noneFoundEnded);
    expect(shown).not.toContain(fr.owed.trailer.noneFoundEnded);
  });

  it("says what could not be checked, and a folder that could not be read, never « nothing lacks »", () => {
    const unread = said([{ code: "step.scrape.image_unread", params: { name: "Nosferatu", part: "poster" } }]);
    const folder = said([{ code: "step.scrape.folder_unreadable", params: { name: "Nosferatu" } }]);

    expect(unread.replace(/\|+/g, "|")).toContain(`|${fr.screens.media.unchecked}|${fr.surfaces.card.lacks.part.poster}|`);
    expect(unread).not.toContain(fr.screens.media.lacks);
    expect(folder.replace(/\|+/g, "|")).toContain(`|${fr.screens.media.lacks}|${fr.screens.media.unread}|`);
  });

  it("is not drawn when nothing lacks", () => {
    expect(said(undefined)).not.toContain(fr.screens.media.lacks);
  });
});
