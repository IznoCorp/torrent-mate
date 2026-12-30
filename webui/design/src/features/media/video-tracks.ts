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
 * @param track Whose: its code, null when the file names none, and whether it is said to be the original version.
 * @param t The translator.
 * @returns Its name; the code itself when nothing names it.
 */
function languageName(track: { language: string | null; original: boolean }, t: TFunction): string {
  const code = track.language;
  if (code === null) return t(track.original ? "screens.media.tracks.originalVersion" : "screens.media.tracks.noLanguage");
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
    return languageName(one, t) + (whole && said !== "" ? ` (${said})` : "");
  });
}

/**
 * Subtitles in words.
 *
 * @param subtitles Them: those of one video, or those no episode is known to go with.
 * @param t The translator.
 * @param unplaced Whether they are the second.
 * @returns Each subtitle in words: its language, whether it is the forced one, whether it is a file apart.
 */
function subtitlesOf(subtitles: Tracks["subtitles"], t: TFunction, unplaced = false): string[] {
  return subtitles.map((one) => {
    const marks = [
      ...(one.forced ? [t("screens.media.tracks.forced")] : []),
      ...(one.external ? [t("screens.media.tracks.external")] : []),
      ...(unplaced ? [t("screens.media.tracks.episodeUnknown")] : []),
    ];
    return languageName(one, t) + (marks.length > 0 ? ` (${marks.join(", ")})` : "");
  });
}

/**
 * Joins what each video holds: a fact once, and how many videos hold it when they are not all to.
 *
 * @param held The facts of each video read.
 * @param total How many videos there are, those not read included.
 * @param none What is said when none holds any.
 * @param t The translator.
 * @param beside What is said of no video in particular.
 * @returns The line.
 */
function line(held: string[][], total: number, none: string, t: TFunction, beside: string[] = []): string {
  if (held.length === 0) return [t("screens.media.unread"), ...beside].join(", ");
  const counts = new Map<string, number>();
  for (const facts of held) for (const fact of new Set(facts)) counts.set(fact, (counts.get(fact) ?? 0) + 1);
  const said = [...counts].map(([fact, count]) =>
    count === total ? fact : t("screens.media.tracks.some", { fact, count, total }));
  said.push(...beside);
  if (said.length === 0) said.push(none);
  if (held.length < total) said.push(t("screens.media.tracks.unread", { count: total - held.length }));
  return said.join(", ");
}

/**
 * Says what a medium's files hold.
 *
 * @param files The files the server measured.
 * @param t The translator.
 * @returns The three lines, « non lu » for files no pass has read, and how many folders could not be read (a disk that
 *     is not there); null when there is no video and nothing was left unread.
 */
export function trackLines(files: Pick<MediaFiles, "videos" | "unread" | "unplacedSubtitles">, t: TFunction): TrackLines | null {
  const { videos, unread } = files;
  if (videos.length === 0 && unread === 0) return null;
  const read = videos.flatMap((one) => (one.tracks ? [one.tracks] : []));
  const alone = videos.length === 1;
  const strays = [...new Set(subtitlesOf(files.unplacedSubtitles, t, true))];
  const say = (facts: (tracks: Tracks) => string[], none: string, beside?: string[]) =>
    line(read.map(facts), videos.length, none, t, beside)
    + (unread > 0 && videos.length > 0 ? `, ${t("screens.media.tracks.foldersUnread", { count: unread })}` : "");
  return {
    image: say(imageOf, t("screens.media.unknownFeminine")),
    audio: say((one) => audioOf(one, t, alone), t("screens.media.tracks.noAudio")),
    subtitles: say((one) => subtitlesOf(one.subtitles, t), t("screens.media.tracks.noSubtitles"), strays),
  };
}
