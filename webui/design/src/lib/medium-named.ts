// How a medium is named beside another of the same title: by its year, else by its provider's number.
//
// ONE SET OF WORDS for every sentence that puts two media side by side: what Plex recognised and what is held, what a
// folder is called and what was chosen for it. « « Alone » identifié comme « Alone » » said nothing.
import i18next from "i18next";
import { baseTitle } from "./titles";

/** A medium as a sentence may name it. */
export type Named = { title: string; year?: number | null; provider?: string; id?: number | string };

/**
 * Whether two media bear one title, their year and the case of their letters aside.
 *
 * @param one A title.
 * @param other Another.
 * @returns True when they do.
 */
export function sameTitle(one: string, other: string): boolean {
  return baseTitle(one).localeCompare(baseTitle(other), undefined, { sensitivity: "base" }) === 0;
}

/**
 * A medium's number at its provider, as a sentence says it.
 *
 * @param provider The provider.
 * @param id The number there.
 * @returns « TMDB 334 ».
 */
export function numberSaid(provider: string, id: unknown): string {
  return `${provider.toUpperCase()} ${String(id)}`;
}

/**
 * A medium's name, in its quotation marks, with what tells it from the others it is said beside.
 *
 * @param medium The medium.
 * @param others The media it could be taken for.
 * @returns Its title; with its year where another bears that title; with its number where that one is of its year too.
 */
export function mediumNamed(medium: Named, others: readonly Named[] = []): string {
  const { title, year, provider, id } = medium;
  const alike = others.filter((other) => sameTitle(other.title, title));
  if (alike.length === 0) return i18next.t("medium.titled", { title });
  if (year != null && alike.every((other) => other.year !== year))
    return i18next.t("medium.ofYear", { title: baseTitle(title), year });
  if (provider === undefined || id === undefined) return i18next.t("medium.titled", { title });
  return i18next.t("medium.numbered", { title, number: numberSaid(provider, id) });
}
