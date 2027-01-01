// How a rule, and a title it matched, say themselves.
import i18next from "i18next";

import { sizeOf } from "../../lib/byte-size";
import { dateLabel, today } from "../../lib/clock";
import type { FollowRule } from "../../lib/follow-rules";
import type { Schemas } from "../../lib/contract-schemas";
import type { Kinds, RuleMatch } from "./queries";

/** The most titles one call asks for: the contract's own bound. */
export const REQUESTS_PER_CALL = 10;

/** What a rule may be allowed to ask for by itself in a week, and what it is allowed first. */
export const WEEKLY_BOUNDS = [1, 2, 3, 5, 10] as const;
export const FIRST_WEEKLY_BOUND = 2;

/** The criteria, in the order they are offered; the provider lists films alone for the ones marked. */
export const CRITERIA = ["studio", "director", "actor", "collection", "title", "imdb"] as const;
const FILM_ONLY: ReadonlySet<string> = new Set(["director", "collection"]);

/** The oldest year a rule may start from: the first film's. */
const FIRST_YEAR = 1888;
const LAST_YEAR = 2100;

/**
 * Whether a criterion covers films alone.
 *
 * @param criterion The criterion.
 * @returns True for a director and a collection.
 */
export const filmsOnly = (criterion: string): boolean => FILM_ONLY.has(criterion);

/**
 * Reads a year as typed.
 *
 * @param typed What was typed.
 * @returns The year, null when nothing was typed, undefined when it is no year.
 */
export function yearTyped(typed: string): number | null | undefined {
  const text = typed.trim();
  if (text === "") return null;
  const year = /^\d{4}$/.test(text) ? Number(text) : Number.NaN;
  return year >= FIRST_YEAR && year <= LAST_YEAR ? year : undefined;
}

/**
 * The kinds a rule covers, in words.
 *
 * @param kinds The kinds.
 * @returns « Films et séries », « Films » or « Séries ».
 */
export const kindsLabel = (kinds: Kinds): string => i18next.t(`screens.rules.kinds.${kinds}`);

/**
 * What a rule is, on one line: its criterion, its kinds, its first year.
 *
 * @param rule The rule.
 * @returns The line.
 */
export function ruleLine(rule: FollowRule): string {
  return [
    i18next.t(`screens.rules.criteria.${rule.criterion}`),
    kindsLabel(rule.kinds),
    rule.sinceYear === null ? null : i18next.t("screens.rules.since", { year: rule.sinceYear }),
    rule.paused ? i18next.t("screens.rules.pausedMark") : null,
  ].filter((one) => one !== null).join(" · ");
}

/**
 * What some proposals would weigh, in words.
 *
 * @param estimate The estimate.
 * @returns The size and what it leaves out; a sentence of its own when nothing tells a size.
 */
export function estimateLine(estimate: Schemas["SizeEstimate"]): string {
  if (estimate.bytes === 0) return i18next.t("screens.rules.sizeUnknown");
  const size = i18next.t("screens.rules.sizeAbout", { size: sizeOf(estimate.bytes) });
  return estimate.unknown === 0 ? size : `${size} ${i18next.t("screens.rules.sizeLeavesOut", { count: estimate.unknown })}`;
}

/**
 * How much of what the provider counts was read, when it is not all.
 *
 * @param criterion What the rule matches on.
 * @param read How many titles were read.
 * @param total How many the provider counts.
 * @returns The sentence, null when everything was read.
 */
export function partRead(criterion: string, read: number, total: number): string | null {
  if (read >= total) return null;
  return i18next.t(criterion === "title" ? "screens.rules.partOfWords" : "screens.rules.partOf", { count: read, total });
}

/**
 * What a title is, on one line: its kind, its date, its episodes.
 *
 * @param match The title.
 * @returns The line.
 */
export function matchLine(match: RuleMatch): string {
  const ahead = match.releaseDate !== null && match.releaseDate > today();
  return [
    i18next.t(match.kind === "movie" ? "common.film" : "common.series"),
    match.releaseDate === null ? i18next.t("screens.rules.undated")
      : ahead ? i18next.t("screens.rules.releasedOn", { date: dateLabel(match.releaseDate) ?? match.releaseDate })
        : String(match.year ?? ""),
    match.episodes === null ? null : i18next.t("common.catalogueEpisodes", { count: match.episodes }),
  ].filter((one) => one !== null && one !== "").join(" · ");
}
