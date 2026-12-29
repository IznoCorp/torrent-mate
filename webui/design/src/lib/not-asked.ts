// That a medium is not the one asked for, in the one sentence every surface says it with: the torrent's card, its
// removal, and the acquisition's own card and panels.
import i18next from "i18next";

/**
 * That a medium was identified as another than the one its request asked for.
 *
 * @param kind What it is: a film, or a show, its season or its episode.
 * @param askedFor The title asked for; absent when nothing contradicts it.
 * @returns The sentence, naming what was asked for; null when nothing contradicts it.
 */
export function notAskedSaid(kind: string | null | undefined, askedFor: string | null | undefined): string | null {
  if (askedFor == null) return null;
  return i18next.t(`screens.torrents.${kind === "movie" ? "notAsked" : "notAskedShow"}`, { asked: askedFor });
}
