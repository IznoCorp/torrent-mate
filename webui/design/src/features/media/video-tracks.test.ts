// The sheet of a film just filed said its name and nothing of its quality, though the server had read its tracks.
import { beforeAll, describe, expect, it } from "vitest";
import i18next from "../../i18n";
import type { MediaFiles } from "../../lib/media-files";
import { trackLines } from "./video-tracks";

type Video = MediaFiles["videos"][number];
type Tracks = NonNullable<Video["tracks"]>;

const FRENCH = { language: "fr", codec: "DDP", channels: 6, atmos: true, original: false };
const video = (tracks: Partial<Tracks> | null): Video => ({
  name: "x.mkv", sizeBytes: 1,
  tracks: tracks === null ? null : { resolution: "1080p", codec: "HEVC", audio: [FRENCH], subtitles: [], ...tracks },
});

/** An answer whose every folder was read. */
const files = (videos: Video[], rest: Partial<MediaFiles> = {}) => ({ videos, unread: 0, unplacedSubtitles: [], ...rest });

beforeAll(() => i18next.changeLanguage("fr"));

describe("what a medium's files hold", () => {
  it("says every track of a film, the subtitle beside it included", () => {
    expect(trackLines(files([video({
      audio: [FRENCH, { language: "en", codec: "DTS", channels: 2, atmos: false, original: false }],
      subtitles: [
        { language: "fr", forced: true, external: false, original: false }, { language: "en", forced: false, external: true, original: false },
        { language: null, forced: false, external: false, original: false },
      ],
    })]), i18next.t)).toEqual({
      image: "1080p · HEVC",
      audio: "français (DDP Atmos 5.1), anglais (DTS 2.0)",
      subtitles: "français (forcés), anglais (fichier à part), langue non précisée",
    });
  });

  it("says « version originale » of a track whose file says no more, never a language", () => {
    const vo = { language: null, original: true };
    expect(trackLines(files([video({
      audio: [FRENCH, { ...FRENCH, ...vo }], subtitles: [{ ...vo, forced: true, external: false }],
    })]), i18next.t)).toMatchObject({
      audio: "français (DDP Atmos 5.1), version originale (DDP Atmos 5.1)", subtitles: "version originale (forcés)",
    });
  });

  it("says a show's facts once, and how many episodes hold those that are not all's", () => {
    const lines = trackLines(files([
      video({ subtitles: [{ language: "fr", forced: false, external: true, original: false }] }), video({ resolution: "720p" }), video(null),
    ]), i18next.t);

    expect(lines).toEqual({
      image: "1080p · HEVC (1 sur 3), 720p · HEVC (1 sur 3), non lus : 1",
      audio: "français (2 sur 3), non lus : 1",
      subtitles: "français (fichier à part) (1 sur 3), non lus : 1",
    });
  });

  it("tells a file with no subtitle from one nobody read, and a tag that is no code as it stands", () => {
    expect(trackLines(files([video({ audio: [{ ...FRENCH, language: "!" }] })]), i18next.t))
      .toMatchObject({ audio: "! (DDP Atmos 5.1)", subtitles: "aucun" });
    expect(trackLines(files([video(null)]), i18next.t)).toEqual({ image: "non lu", audio: "non lu", subtitles: "non lu" });
    expect(trackLines(files([]), i18next.t)).toBeNull();
  });

  it("says the folders of a disk that is not there were not read, and never speaks for their files", () => {
    expect(trackLines(files([video({})], { unread: 1 }), i18next.t)).toEqual({
      image: "1080p · HEVC, dossiers non lus : 1",
      audio: "français (DDP Atmos 5.1), dossiers non lus : 1",
      subtitles: "aucun, dossiers non lus : 1",
    });
    expect(trackLines(files([], { unread: 1 }), i18next.t)).toEqual({ image: "non lu", audio: "non lu", subtitles: "non lu" });
  });

  it("says a subtitle file whose episode is not known, never that there is none", () => {
    const stray = { language: "fr", forced: false, external: true, original: false };
    expect(trackLines(files([video({}), video({})], { unplacedSubtitles: [stray, stray] }), i18next.t)?.subtitles)
      .toBe("français (fichier à part, épisode non reconnu)");
  });
});
