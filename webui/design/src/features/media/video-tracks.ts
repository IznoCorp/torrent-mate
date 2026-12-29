// What a medium's files hold, in words: the image, the audio and the subtitles, as the server read them from the
// files themselves. One file says every track; several, a show's episodes, say each fact once and how many hold it.
import i18next, { type TFunction } from "i18next";
import type { MediaFiles } from "../../lib/media-files";
import type { Schemas } from "../../lib/contract-schemas";

type Tracks = Schemas["VideoTracks"];

/** The three lines of a medium's files. */
export type TrackLines = { image: string; audio: string; subtitles: string };

/** The speakers a number of channels means, where the count alone reads as another one. */
const LAYOUTS: Record<number, string> = { 1: "1.0", 2: "2.0", 3: "2.1", 6: "5.1", 7: "6.1", 8: "7.1" };

/**
 * Names a language in the interface's own.
 *
 * @param code Its code, null when the file names none.
 * @param t The translator.
 * @returns Its name; the code itself when nothing names it.
 */
function languageName(code: string | null, t: TFunction): string {
  if (code === null) return t("screens.media.tracks.noLanguage");
  try {
    return new Intl.DisplayNames(i18next.language, { type: "language" }).of(code) ?? code;
  } catch {
    return code; // a tag of the file's own that is no language code
  }
}

/** The image of one video: its resolution and its codec. */
const imageOf = (tracks: Tracks): string[] =>
  [[tracks.resolution, tracks.codec].filter((one) => one !== null).join(" · ")].filter((one) => one !== "");

/**
 * The audio tracks of one video.
 *
 * @param tracks What it holds.
 * @param t The translator.
 * @param whole Whether the codec and the speakers are said too.
 * @returns Each track in words.
 */
function audioOf(tracks: Tracks, t: TFunction, whole: boolean): string[] {
  return tracks.audio.map((one) => {
    const how = [one.codec, one.atmos ? "Atmos" : null, one.channels === null ? null : LAYOUTS[one.channels] ?? String(one.channels)];
    const said = how.filter((part) => part !== null).join(" ");
    return languageName(one.language, t) + (whole && said !== "" ? ` (${said})` : "");
  });
}

/**
 * The subtitles of one video.
 *
 * @param tracks What it holds.
 * @param t The translator.
 * @returns Each subtitle in words: its language, whether it is the forced one, whether it is a file apart.
 */
function subtitlesOf(tracks: Tracks, t: TFunction): string[] {
  return tracks.subtitles.map((one) => {
    const marks = [
      ...(one.forced ? [t("screens.media.tracks.forced")] : []),
      ...(one.external ? [t("screens.media.tracks.external")] : []),
    ];
    return languageName(one.language, t) + (marks.length > 0 ? ` (${marks.join(", ")})` : "");
  });
}

/**
 * Joins what each video holds: a fact once, and how many videos hold it when they are not all to.
 *
 * @param held The facts of each video read.
 * @param total How many videos there are, those not read included.
 * @param none What is said when none holds any.
 * @param t The translator.
 * @returns The line.
 */
function line(held: string[][], total: number, none: string, t: TFunction): string {
  if (held.length === 0) return t("screens.media.unread");
  const counts = new Map<string, number>();
  for (const facts of held) for (const fact of new Set(facts)) counts.set(fact, (counts.get(fact) ?? 0) + 1);
  const said = [...counts].map(([fact, count]) =>
    count === total ? fact : t("screens.media.tracks.some", { fact, count, total }));
  if (said.length === 0) said.push(none);
  if (held.length < total) said.push(t("screens.media.tracks.unread", { count: total - held.length }));
  return said.join(", ");
}

/**
 * Says what a medium's files hold.
 *
 * @param videos The videos the server measured.
 * @param t The translator.
 * @returns The three lines, « non lu » for files no pass has read; null when there is no video.
 */
export function trackLines(videos: MediaFiles["videos"], t: TFunction): TrackLines | null {
  if (videos.length === 0) return null;
  const read = videos.flatMap((one) => (one.tracks ? [one.tracks] : []));
  const alone = videos.length === 1;
  const say = (facts: (tracks: Tracks) => string[], none: string) => line(read.map(facts), videos.length, none, t);
  return {
    image: say(imageOf, t("screens.media.unknownFeminine")),
    audio: say((one) => audioOf(one, t, alone), t("screens.media.tracks.noAudio")),
    subtitles: say((one) => subtitlesOf(one, t), t("screens.media.tracks.noSubtitles")),
  };
}
