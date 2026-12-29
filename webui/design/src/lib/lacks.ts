// What a medium lacks once scraped, said together: a poster, an episode's image, a sheet (`QueueCard.lacks`,
// `MediaSheet.lacks`).
//
// NO FAILURE: the medium goes on and is filed. The engine gives one reason an image; a season of twenty episodes
// without images reads as one phrase, never twenty lines.
import i18next from "i18next";

import type { Schemas } from "./contract-schemas";
import { knownReasonInWords } from "./reasons";

type StepReason = Schemas["StepReason"];

/** What is not there, or is there for want of better, in phrases; what no phrase groups keeps its own sentence. */
export type Lacks = {
  /** What is missing, or null when nothing is. */
  missing: string | null;
  /** What an image of the video stands in for, or null when none does. */
  standIn: string | null;
  /** What is there and could not be checked, or null when all could. */
  unread: string | null;
  /** Whether the folder itself could not be read: nothing is then known of what it lacks. */
  folderUnread: boolean;
  /** The reasons that name no part, each in its own sentence. */
  others: string[];
};

/** The code of an image taken from the video, no provider having given one. */
const STAND_IN = "step.scrape.image_stand_in";

/** The code of an image that is there and that nothing could check. */
const UNREAD = "step.scrape.image_unread";

/** The code of a folder that could not be read. */
const FOLDER_UNREAD = "step.scrape.folder_unreadable";

/** The parts, in the order they are said. */
const PARTS = ["poster", "landscape", "season_poster", "episode_image", "episode_nfo"] as const;

/**
 * Several phrases as one, in the reader's language.
 *
 * @param phrases The phrases, at least one.
 * @returns The list.
 */
const joined = (phrases: string[]): string =>
  new Intl.ListFormat(i18next.language, { type: "conjunction" }).format(phrases);

/**
 * The parts some reasons name, as one phrase.
 *
 * @param reasons The reasons, each naming its part.
 * @returns The phrase, or null when there is none.
 */
function partsSaid(reasons: readonly StepReason[]): string | null {
  const said = PARTS.flatMap((part) => {
    const ofPart = reasons.filter((one) => one.params.part === part);
    if (ofPart.length === 0) return [];
    const places = new Set(ofPart.map(({ params }) =>
      params.episode === undefined ? String(params.season ?? "") : `${params.season}×${params.episode}`));
    return [i18next.t(`surfaces.card.lacks.part.${part}`, { count: places.size, list: joined([...places]) })];
  });
  return said.length === 0 ? null : joined(said);
}

/**
 * A reason's sentence with its full stop: the catalogue's have none, and another sentence follows it here.
 *
 * @param sentence The sentence, or null when this build has no words for the reason.
 * @returns It, ended.
 */
const ended = (sentence: string | null): string | null =>
  sentence === null || /[.?!]$/.test(sentence) ? sentence : `${sentence}.`;

/**
 * What a medium lacks, grouped by what it is.
 *
 * @param lacks The reasons served, or undefined when nothing lacks.
 * @returns The phrases.
 */
export function lacksOf(lacks: readonly StepReason[] | undefined): Lacks {
  const all = lacks ?? [];
  const named = all.filter((one) => PARTS.some((part) => part === one.params.part));
  return {
    missing: partsSaid(named.filter((one) => one.code !== STAND_IN && one.code !== UNREAD)),
    standIn: partsSaid(named.filter((one) => one.code === STAND_IN)),
    unread: partsSaid(named.filter((one) => one.code === UNREAD)),
    folderUnread: all.some((one) => one.code === FOLDER_UNREAD),
    others: all.filter((one) => !named.includes(one)).flatMap((one) => ended(knownReasonInWords(one)) ?? []),
  };
}

/**
 * What a card or its journey says of what its medium lacks.
 *
 * @param lacks The reasons served, or undefined when nothing lacks.
 * @param filed Whether the medium is in the library.
 * @returns The sentences, none when nothing lacks.
 */
export function lacksSentences(lacks: readonly StepReason[] | undefined, filed: boolean): string[] {
  const { missing, standIn, unread, others } = lacksOf(lacks);
  return [
    ...(missing === null ? []
      : [i18next.t(filed ? "surfaces.card.lacks.filedMissing" : "surfaces.card.lacks.missing", { what: missing })]),
    ...(standIn === null ? [] : [i18next.t("surfaces.card.lacks.standIn", { what: standIn })]),
    ...(unread === null ? [] : [i18next.t("surfaces.card.lacks.unread", { what: unread })]),
    ...others,
  ];
}
