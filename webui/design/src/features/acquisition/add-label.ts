// The word a search result's act carries, composed once.
//
// The result's panel offers the act and the add screen's card wears the chip
// once it is done, and the two must say the same thing — the only way to be
// sure of that is for there to be one sentence to say it. « Associer » is not a
// synonym of « Ajouter »: identifying a stuck folder tells the pipeline WHICH
// medium the folder is, and creates no follow. The words are `screens.add.verb`.
import i18next from "i18next";
import { isAddKept } from "../../lib/adds-out";
import { providerAddress } from "../../lib/held-identity";
import { providerName } from "../../lib/recommendation-sources";
import { identifying, isAdded, isAsking } from "./add-visit";
import type { SearchResult } from "./types";

/**
 * The label of a search result's act: before it, while its ask is out, and once it is done.
 *
 * A film is added and a series followed; in the identify mode both are
 * associated. Once done the label says so with a check. No ellipsis: the act
 * happens on the spot, and a held film — the one case that asks a question —
 * is offered its own act, « Remplacer… » (`replacesHeld`, `replace-film.ts`).
 *
 * @param result The search result.
 * @returns The label.
 */
export function addVerb(result: SearchResult): string {
  const identify = identifying();
  const film = result.kind === "movie";
  const say = (key: string) => i18next.t(`screens.add.verb.${key}`);
  if (isAdded(result)) {
    return say(identify ? "associated" : film ? "added" : "followed");
  }
  if (isAsking(result)) return say(film ? "adding" : "following");
  return say(identify ? "associate" : film ? "add" : "follow");
}

/**
 * What a result the follows held already list is called.
 *
 * AN ADD THE OUTBOX KEEPS is listed there too, optimistically, and the server knows nothing of it.
 *
 * @param result The search result.
 * @returns That it is followed already, or that its add waits to be sent.
 */
export function followedWords(result: SearchResult): string {
  if (!isAddKept(result)) return i18next.t("screens.add.alreadyFollowed");
  return i18next.t(`screens.add.verb.${result.kind === "movie" ? "addKept" : "followKept"}`);
}

/**
 * The line a search result carries under its title: its year when the provider
 * gives one, its kind, and the provider it comes from.
 *
 * A KIND IS A VALUE (K3-G8) and the interface says it in its own words; a year
 * is a number or nothing, and nothing leaves the line without it rather than
 * printing the absence.
 *
 * @param result The search result.
 * @returns The line, in the interface's language.
 */
export function resultLine(result: SearchResult): string {
  const kind = i18next.t(result.kind === "movie" ? "common.film" : "common.series");
  // ITS OWN PROVIDER, never one word for all: a show only TVDB knows read « TMDB ».
  const provider = providerName(providerAddress(result.ids, result.kind)?.provider ?? "");
  return result.year === null
    ? i18next.t("panels.add.metaNoYear", { kind, provider })
    : i18next.t("panels.add.meta", { year: result.year, kind, provider });
}
