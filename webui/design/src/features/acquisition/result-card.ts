// A PROVIDER RESULT'S CARD on the « + » screen, whether a title or an identifier found it.
import i18next from "i18next";
import { mediumCardMarkup } from "./card-markup";
import { addVerb, followedWords, resultLine } from "./add-label";
import { identifying, isAdded, isAsking } from "./add-visit";
import { replacesHeld } from "./add-held";
import { followedAlready, followedByOthersOnly } from "./followed-already";
import { followedWith } from "../../lib/co-followers";
import { heldRights } from "../../lib/account";
import { requestedAlready, requestUnread } from "./requested-already";
import type { Follow, SearchResult } from "./types";

/**
 * Whether the reader already follows a result.
 *
 * THE FOLLOWS HELD SAY IT, not the search's own flag, which was true when the search was answered: a follow removed
 * since would still be called followed. The flag speaks while the follows are unread. ONE ONLY OTHERS FOLLOW is not
 * the reader's: it is followed too (operator, 2026-12-30).
 *
 * @param result The result.
 * @param follows The follows held, undefined while unread.
 * @returns True when it is followed.
 */
export function isFollowed(result: SearchResult, follows: readonly Follow[] | undefined): boolean {
  return follows === undefined ? result.followed
    : followedAlready(follows, result) !== undefined && followedByOthersOnly(follows, result) === null;
}

/**
 * Who follows a result the reader does not.
 *
 * @param result The result.
 * @param follows The follows held, undefined while unread.
 * @returns Their names, or null.
 */
export function othersFollow(result: SearchResult, follows: readonly Follow[] | undefined): string | null {
  return follows === undefined || replacesHeld(result) ? null : followedByOthersOnly(follows, result)?.names ?? null;
}

/**
 * What a result already is, as its card's chip says it.
 *
 * WHAT THIS VISIT DID FIRST, then what stood before it. An identification follows nothing, so a follow is not its
 * business; a medium the library holds is its ordinary case.
 *
 * @param result The result.
 * @param follows The follows held, undefined while unread.
 * @returns The chip, or null for a medium nothing is known of.
 */
function chipOf(result: SearchResult, follows: readonly Follow[] | undefined): { tone: string; text: string } | null {
  const identify = identifying();
  if (isAdded(result)) return { tone: "success", text: addVerb(result) };
  // THE ASK IS OUT: the follows held already list it, optimistically, and « already followed » would be its answer.
  if (isAsking(result)) return { tone: "info", text: addVerb(result) };
  if (!identify && isFollowed(result, follows)) {
    const names = followedWith(followedAlready(follows ?? [], result), heldRights());
    return { tone: "info", text: names === null ? followedWords(result) : i18next.t("screens.add.alreadyFollowedWith", { names }) };
  }
  const names = identify || replacesHeld(result) ? null : othersFollow(result, follows);
  if (names !== null) return { tone: "neutral", text: i18next.t("screens.add.followedBy", { names }) };
  if (!identify && requestedAlready(result) !== null) return { tone: "info", text: i18next.t("screens.add.alreadyRequested") };
  if (result.owned) return { tone: identify ? "success" : "warning", text: i18next.t("screens.add.alreadyInLibrary") };
  return null;
}

/**
 * One result's card.
 *
 * @param result The result.
 * @param position Where it stands (`resultAt`): what its panel and its act name it by.
 * @param follows The follows held, undefined while unread.
 * @param withAct Whether the card carries its act. A list to browse keeps it in the panel, where the facts are; the
 *   media an identifier names were asked for by it, and the act is the one thing left to do. A title others follow
 *   carries « Suivre aussi » in either: who follows it is said there, and the answer belongs beside it. // french-ok: the act's words
 * @returns The card's markup.
 */
export function resultCard(
  result: SearchResult, position: string, follows: readonly Follow[] | undefined, withAct = false,
): string {
  // A FILM THE LIBRARY HOLDS is followed again by nobody, whoever asked for it.
  const joins = !identifying() && !replacesHeld(result) && othersFollow(result, follows) !== null;
  const spent = isAdded(result) || isAsking(result)
    || (!identifying() && !joins && (isFollowed(result, follows) || replacesHeld(result) || requestedAlready(result) !== null || requestUnread(result)));
  return mediumCardMarkup({
    title: result.title,
    k: result.kind,
    secondaryLine: resultLine(result),
    overview: result.overview,
    chip: chipOf(result, follows),
    panel: `add:${position}`,
    poster: result.poster,
    ids: result.ids,
  }, (withAct || joins) && !spent ? { foot: { label: joins ? i18next.t("panels.follow.followToo") : addVerb(result), solid: true, attributes: { "data-add": position } } } : {});
}
