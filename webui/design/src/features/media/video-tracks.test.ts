// The sheet of a film just filed said its name and nothing of its quality, though the server had read its tracks.
import { beforeAll, describe, expect, it } from "vitest";
import i18next from "../../i18n";
import type { MediaFiles } from "../../lib/media-files";
import { trackLines } from "./video-tracks";

type Video = MediaFiles["videos"][number];
type Tracks = NonNullable<Video["tracks"]>;

const FRENCH = { language: "fr", codec: "EAC3", channels: 6, atmos: true };
const video = (tracks: Partial<Tracks> | null): Video => ({
  name: "x.mkv", sizeBytes: 1,
  tracks: tracks === null ? null : { resolution: "1080p", codec: "HEVC", audio: [FRENCH], subtitles: [], ...tracks },
});

beforeAll(() => i18next.changeLanguage("fr"));

describe("what a medium's files hold", () => {
  it("says every track of a film, the subtitle beside it included", () => {
    expect(trackLines([video({
      audio: [FRENCH, { language: "en", codec: "DTS", channels: 2, atmos: false }],
      subtitles: [
        { language: "fr", forced: true, external: false }, { language: "en", forced: false, external: true },
        { language: null, forced: false, external: false },
      ],
    })], i18next.t)).toEqual({
      image: "1080p · HEVC",
      audio: "français (EAC3 Atmos 5.1), anglais (DTS 2.0)",
      subtitles: "français (forcés), anglais (fichier à part), langue non précisée",
    });
  });

  it("says a show's facts once, and how many episodes hold those that are not all's", () => {
    const lines = trackLines([
      video({ subtitles: [{ language: "fr", forced: false, external: true }] }), video({ resolution: "720p" }), video(null),
    ], i18next.t);

    expect(lines).toEqual({
      image: "1080p · HEVC (1 sur 3), 720p · HEVC (1 sur 3), non lus : 1",
      audio: "français (2 sur 3), non lus : 1",
      subtitles: "français (fichier à part) (1 sur 3), non lus : 1",
    });
  });

  it("tells a file with no subtitle from one nobody read, and a tag that is no code as it stands", () => {
    expect(trackLines([video({ audio: [{ ...FRENCH, language: "!" }] })], i18next.t))
      .toMatchObject({ audio: "! (EAC3 Atmos 5.1)", subtitles: "aucun" });
    expect(trackLines([video(null)], i18next.t)).toEqual({ image: "non lu", audio: "non lu", subtitles: "non lu" });
    expect(trackLines([], i18next.t)).toBeNull();
  });
});
