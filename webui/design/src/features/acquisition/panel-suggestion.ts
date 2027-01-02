// A suggestion's panel — what a long press on a Découvrir card raises.
//
// It lives with Acquisitions because that is what makes it change: what is
// proposed, why, and what one may do about it.
//
// NO ADDRESS, and the reasoning is `ui/panel/contract.ts`'s own: this panel is
// keyed on an INDEX into the deck's order, and a panel keyed on a position in a
// list the engine regenerates would, after that list moved, reopen about
// something the operator never asked for. Addressing it by TITLE is available
// and refused — the same title can appear in the suggestions and in the add
// results, so which panel opens becomes a behaviour decision. Preserved rather
// than revisited.
import { icons } from "../../lib/shell-doors";
import type { Schemas } from "../../lib/contract-schemas";
import i18next from "i18next";
import { ratingOf } from "../../lib/byte-size";
import { identityTarget, providerAddress } from "../../lib/held-identity";
import { registerProducer, type Action, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { heldRights } from "../../lib/account";
import { profileDoor } from "./act-rights";
import { followActions, suggestionsQuery } from "./queries";
import { followedAlready, followedByOthersOnly } from "./followed-already";
import { joinNote } from "./join-follow";
import { factsLine, reasonSegments, skipWord } from "./suggestion-words";


/** One suggestion, as the deck draws it. */
type Suggestion = Schemas["Suggestion"];

/**
 * The act that takes a suggestion, which leads its panel: no card holds it.
 *
 * A TITLE OF THE WATCHLIST THAT ALREADY STANDS IS NOT ASKED FOR AGAIN, save a show the library holds: its follow
 * brings the episodes that are missing, as on the « + » screen. OTHERS FOLLOW IT: it is followed too. THE READER'S
 * OWN FOLLOW HOLDS IT, from the tap on: a title of the list stays there, and is not offered a second time.
 *
 * @param suggestion The suggestion.
 * @returns The act, or null where nothing is left to ask.
 */
export function followAct(suggestion: Suggestion): Action | null {
  if (suggestion.standing && !(suggestion.kind === "show" && suggestion.standing === "held")) return null;
  const follows = followActions?.all() ?? [];
  const theirs = followedByOthersOnly(follows, suggestion);
  if (theirs === null && followedAlready(follows, suggestion) !== undefined) return null;
  return {
    // THE VERB FOLLOWS THE KIND: a film is ADDED and a series is FOLLOWED, which is §5 read from the interface's
    // side — the one has an end and the other does not.
    text: i18next.t(theirs !== null ? "panels.follow.followToo" : suggestion.kind === "movie"
      ? "panels.suggestion.addFilm"
      // A SHOW ALREADY SEEN IS TAKEN UP AGAIN, not followed for the first time (the operator, 2027-01-02).
      : suggestion.why.code === "new_season" ? "panels.follow.relaunchFollow" : "panels.suggestion.followSeries"),
    icone: icons.plus,
    ton: "primary",
    target: { follow: suggestion.title, sugid: suggestion.id },
  };
}

/**
 * Builds a suggestion's descriptor.
 *
 * Args:
 *     id: The suggestion's id. NEVER ITS PLACE in the reserve: read again while the panel is open, the reserve holds
 *         another title there.
 *     cache: What the query cache holds.
 *
 * Returns:
 *     The descriptor, or null while the reserve has not landed or holds it
 *     no more.
 */
function suggestionPanel(id: string, cache: PanelCache): PanelDescriptor | null {
  const reserve = cache.held<Schemas["SuggestionPage"]>(suggestionsQuery.queryKey)?.suggestions;
  const suggestion = reserve?.find((one) => one.id === id);
  if (suggestion === undefined) return null;
  const translate = i18next.t.bind(i18next);
  const isFilm = suggestion.kind === "movie";
  const heldShow = !isFilm && suggestion.standing === "held";
  const askable = followAct(suggestion) !== null;
  // OTHERS FOLLOW IT: nothing already asked for is asked again (operator, 2026-12-30).
  const theirs = followedByOthersOnly(followActions?.all() ?? [], suggestion);
  return {
    title: suggestion.title,
    poster: { t: suggestion.title, k: suggestion.kind, source: suggestion.poster },
    // NO RATING CAME, NONE IS SAID (row 940).
    meta: suggestion.rating === null
      ? factsLine(suggestion)
      : translate("panels.suggestion.metaRating", { facts: factsLine(suggestion), rating: ratingOf(suggestion.rating) }),
    blocs: [
      { type: "note", text: reasonSegments(suggestion.why) },
      {
        type: "actions",
        actions: [
          followAct(suggestion),
          !askable || theirs !== null ? null : profileDoor(suggestion, heldRights()),
          // A TITLE NOBODY IDENTIFIED HAS NO SHEET (§ 11).
          providerAddress(suggestion.ids, suggestion.kind) === null ? null : {
            text: translate("panels.suggestion.seeSheet"),
            icone: icons.eye,
            target: { mediasheet: suggestion.title, ...identityTarget(suggestion.ids, suggestion.kind) },
          },
        ],
      },
      {
        type: "actions",
        secondary: true,
        actions: [
          // BOTH ANSWERS OF A SWIPE, in every view: the gallery has no swipe, and this panel is its only way to either.
          {
            text: skipWord(suggestion),
            icone: icons.right,
            target: { passsug: suggestion.id },
          },
          {
            text: translate("panels.suggestion.notInterested"),
            icone: icons.x,
            ton: "danger",
            target: { dropsug: suggestion.id },
          },
        ],
      },
      !askable ? null : theirs !== null ? { type: "note", text: joinNote(theirs.follow, theirs.names) } : isFilm
        ? { type: "note", text: translate("panels.suggestion.filmLeavesNote") }
        : { type: "note", text: translate(suggestion.why.code === "new_season" ? "panels.add.newSeasonShow" : heldShow ? "panels.add.ownedShow" : "panels.add.unownedShow") },
    ],
  };
}

registerProducer("suggestion", {
  followsEvents: true,
  produce: suggestionPanel,
  needs: [suggestionsQuery],
});
