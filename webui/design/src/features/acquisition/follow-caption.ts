// What a follow's row says of why it waits, since when it is watched and how often it was searched: each line is cut
// where the row ends, and whole in its panel.
import i18next from "i18next";
import { followedByOthers, followedWith, ownPauseWords } from "../../lib/co-followers";
import { dayOf } from "../../lib/clock";
import { grabFailedSentence, heldPickSentence, outcomeSentence } from "../../lib/follow-outcome";
import type { Rights } from "../../lib/rights";
import { askSentence, nextSearchSentence } from "./follow-vocabulary";
import type { Follow } from "./types";

/**
 * Who follows it where the account is not alone, and since when it asked.
 *
 * @param follow The follow.
 * @param rights What the account may do, and who it is.
 * @returns The facts, in the order the row says them.
 */
function followedLine(follow: Follow, rights: Rights): (string | null)[] {
  const theirs = followedByOthers(follow, rights);
  const together = followedWith(follow, rights);
  return [
    theirs !== null ? i18next.t("surfaces.card.followedBy", { names: theirs })
      : together !== null ? i18next.t("surfaces.card.followedWith", { names: together }) : null,
    // THE DATE IS READ OFF `addedAt`, an epoch the server serves, through the frame's own day formatting — never a
    // string it pre-formatted (K3-G10). HELD WITH OTHERS, the date is the reader's own ask and says so.
    follow.addedAt
      ? i18next.t(together === null ? "screens.acquisition.followedSince" : "screens.acquisition.followedSinceYou") + dayOf(follow.addedAt)
      : null,
  ];
}

/**
 * How often a follow was searched.
 *
 * A COUNT IS PRINTED ONLY WHERE A SEARCH RAN: a zero is not a fact — a follow with no wanted row has nothing to search
 * (the reprise carries none), and « never searched » has its own chip (row 615, finding 6).
 *
 * @param follow The follow.
 * @returns The words, or null.
 */
function searchesSaid(follow: Follow): string | null {
  return follow.searches != null && follow.searches > 0
    ? i18next.t(follow.searches > 1 ? "screens.acquisition.searchesMany" : "screens.acquisition.searchesOne", { count: follow.searches })
    : null;
}

const joined = (facts: (string | null)[]): string | undefined => facts.filter(Boolean).join(" · ") || undefined;

/**
 * The last line of a follow's row: what matters most first, since the line is cut where the row ends.
 *
 * @param follow The follow.
 * @param rights What the account may do, and who it is.
 * @param nextEpisode When its next episode airs, in words.
 * @returns The line, or undefined.
 */
export function followCaption(follow: Follow, rights: Rights, nextEpisode: string | null): string | undefined {
  return joined([
    // ITS OWN PAUSE FIRST, the follow going on for the others: its line read like theirs.
    ownPauseWords(follow, rights) === null ? null : i18next.t("surfaces.card.pausedOwn"),
    // THEN THE DATE LOOKED FOR (operator's rulings, 2027-01-02): last, a phone cut it. How often it was searched is its
    // panel's alone.
    nextEpisode,
    ...followedLine(follow, rights),
    // THE EXCEPTION A PERSON ASKED FOR IT ALONE: every other follow is French only.
    follow.subtitlesAccepted === true ? i18next.t("surfaces.card.subtitlesAccepted") : null,
    follow.profileOverride === undefined ? null : i18next.t("surfaces.card.profileOverridden"),
  ]);
}

/**
 * The same facts in its panel, whole: the others of the row's line have their own sentence there.
 *
 * @param follow The follow.
 * @param rights What the account may do, and who it is.
 * @param named Whether the panel already names who follows it.
 * @returns The line, or undefined.
 */
export function followedNote(follow: Follow, rights: Rights, named = false): string | undefined {
  return joined([...followedLine(follow, rights).slice(named ? 1 : 0), searchesSaid(follow)]);
}

/**
 * The reasons its row of « Suivis » says: a refused identifier first, which its count alone calls « sans conclusion ».
 * Its panel leads with that sentence of its own, and a grab refused for the identifier already says it.
 *
 * @param follow The follow.
 * @param scheduled The scheduler's next fire, as `followReasons` reads it.
 * @returns The sentences, in the order the row says them.
 */
export function rowReasons(follow: Follow, scheduled: string | null | undefined): string[] {
  const refused = follow.searchKeyRefused === true && follow.grabFailed !== "key_refused";
  return [...(refused ? [i18next.t("screens.acquisition.searchKeyRefused")] : []), ...followReasons(follow, scheduled)];
}

/**
 * Why a follow stands where it does: one line of its row, and whole in its panel.
 *
 * @param follow The follow.
 * @param scheduled The scheduler's next fire, null where none is scheduled, undefined where it is unread.
 * @param found Whether a release of it waits to be taken: its panel says so, with its own next search.
 * @returns The sentences, in the order the row says them.
 */
export function followReasons(follow: Follow, scheduled: string | null | undefined, found = false): string[] {
  const t = i18next.t.bind(i18next);
  // ANOTHER FILM CAME FOR IT: nothing else is said, since it is no longer searched.
  if (follow.answeredBy !== undefined) return [t("screens.acquisition.answeredBy", { other: follow.answeredBy })];
  // ITS SAVED SETTINGS CANNOT BE READ: no search to count nor to announce.
  if (follow.criteriaUnreadable === true) return [t("surfaces.card.criteriaUnreadable")];
  // WHAT THE FOLLOW'S ASKS SAY, counted per outcome, whatever its status (row 633): a follow with no catalogue reads
  // « Non vérifié » and still says what its rows found. A server that counts none leaves the older sentence.
  const asks = askSentence(follow, scheduled);
  // A FILM AWAITED WHOSE ASKS THE SERVER DOES NOT COUNT still says it is not searched before its release.
  const awaited = follow.releaseDate != null || (follow.releaseUndated === true && follow.status === "disabled");
  return [
    // THE RELEASE HE PICKED WAS NOT TAKEN, AND WHY, FIRST: the limit is said on the card, never in the log alone.
    heldPickSentence(follow.pickHeld, t),
    // FOUND AND NOT TAKEN, or taken and lost: a follow that stays « à récupérer » says what stopped it.
    grabFailedSentence(follow.grabFailed, t),
    ...(asks !== null ? [asks]
      // THE FOLLOW'S OWN DATE WHEN THE PASS SKIPS IT, the scheduler's next fire otherwise (row 611, § 13).
      : awaited ? [nextSearchSentence(follow, scheduled)]
        // « CHERCHÉ, RIEN TROUVÉ » IS NEVER SAID OVER A RELEASE FOUND. // french-ok: the UI's words
        : follow.status === "pending" && !found ? [outcomeSentence(follow, t), nextSearchSentence(follow, scheduled)] : []),
  ].filter((text): text is string => Boolean(text));
}
