// What a release's files really hold, in the words every surface says it with: the card, its panels, and the sentence
// of the question a journey stops on.
import i18next from "i18next";
import type { Schemas } from "./contract-schemas";

type TracksRead = Schemas["TracksRead"];

/**
 * The names of some languages, in the reader's own.
 *
 * @param codes The languages, as the files name them (`en`, `jpn`).
 * @returns The names, joined; a code no name is known for as it comes.
 */
export function languagesInWords(codes: readonly string[]): string {
  const names = new Intl.DisplayNames([i18next.language ?? "fr"], { type: "language", fallback: "code" });
  return codes.map((code) => {
    try {
      return names.of(code) ?? code;
    } catch {
      // A TAG OUTSIDE THE STANDARD is refused by the browser: it is said as the file writes it.
      return code;
    }
  }).join(", ");
}

/**
 * The audio a request accepts, in words.
 *
 * @param accepted The audio accepted: `VF`, `VOSTFR`, `VO`.
 * @returns The words, joined.
 */
export function audioAskedInWords(accepted: readonly string[]): string {
  return accepted.map((one) => i18next.t(`surfaces.card.tracks.asked.${one}`, { defaultValue: one })).join(", ");
}

/**
 * What the files' audio says against the one asked, where it is not simply there.
 *
 * NOT KNOWN IS NEVER SAID AS MISSING: a file that names no language may hold what was asked.
 *
 * @param read What the files hold.
 * @returns The sentence, or null when the audio asked is there.
 */
function audioSaid(read: TracksRead): string | null {
  if (read.audio === "present") return null;
  const said = read.audio === "absent" ? "absent" : read.found.length > 0 ? "unsure" : "unknown";
  return i18next.t(`surfaces.card.tracks.${said}${read.episodes.length > 0 ? "Episodes" : ""}`, {
    asked: audioAskedInWords(read.accepted), found: languagesInWords(read.found), episodes: read.episodes.join(", "),
  });
}

/**
 * What a medium's files really hold, where that differs from what was asked or announced.
 *
 * @param read What was read of its files, if they were.
 * @param audioAsked Whether its card already stops on that question, whose own sentence says the audio.
 * @returns The sentence, or null where there is nothing to say.
 */
export function tracksSaid(read: TracksRead | null | undefined, audioAsked: boolean): string | null {
  if (read == null) return null;
  const lower = read.announcedResolution === undefined ? null : i18next.t("surfaces.card.tracks.lower", {
    announced: read.announcedResolution, real: read.realResolution,
  });
  return [audioAsked ? null : audioSaid(read), lower].filter(Boolean).join(" ") || null;
}
