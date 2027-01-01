// A SEARCH RESULT's panel — what a long press on an `/add` row raises.
//
// A search result is not one of the operator's media yet, so it has a panel of
// its own rather than a follow's: what it offers is the act that WOULD make it
// one, and the sheet to judge it by. **This panel is the only place that
// carries the act** — the row wears no inline button, so it stays the size of a
// row and the decision is taken where the facts are.
//
// A NEW FILE BESIDE `add-screen.tsx`, NEVER A FUNCTION IN IT: that file stands
// at 395 of a 400-line hard ceiling and a single added line there is a red gate.
//
// NO ADDRESS, and the reasoning is `panel-suggestion.ts`'s: the panel is keyed
// on an INDEX into a list the search regenerates.
import { icons } from "../../lib/shell-doors";
import i18next from "i18next";
import { identityTarget } from "../../lib/held-identity";
import { registerProducer, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";

import { identifying, isAdded, isAsking } from "./add-visit";
import { resultAt } from "./result-at";
import { addVerb, followedWords, resultLine } from "./add-label";
import { isFollowed, othersFollow } from "./result-card";
import { followedByOthersOnly } from "./followed-already";
import { joinNote } from "./join-follow";
import { followActions, followsQuery } from "./queries";
import { currentQueueQuery } from "../../lib/queue";
import { replacesHeld } from "./add-held";
import { requestedAlready, requestUnread } from "./requested-already";
import { requestWords } from "../../lib/film-request";
import { heldRights } from "../../lib/account";
import { profileDoor } from "./act-rights";
import { ladderIdOf } from "../../lib/arrival-slots";
import { replacementAsked, replacementOffered } from "./replace-film";

/**
 * Builds a search result's descriptor.
 *
 * Args:
 *     position: Where the result stands (`resultAt`): in the title's list or in the identifier's.
 *     cache: What the query cache holds.
 *
 * Returns:
 *     The descriptor, or null while the search has not answered.
 */
function addPanel(position: string, cache: PanelCache): PanelDescriptor | null {
  const result = resultAt(position);
  if (result === undefined) return null;
  const translate = i18next.t.bind(i18next);
  const identifyingFolder = identifying();
  // THE ACT ASKS A RIGHT, the search beneath it none of it: withdrawn while the result stands, the result is only read,
  // and what was done already goes on being said.
  const may = heldRights().holds(identifyingFolder ? "pipeline.control" : "acquisition.request");
  // SPENT FROM THE TAP: an ask still out is no more offered again than one the server took.
  const done = isAdded(result) || isAsking(result);
  // UNREAD, the search's own answer says it.
  const follows = followActions?.unread() ? undefined : followActions?.all() ?? [];
  const followed = !identifyingFolder && !done && isFollowed(result, follows);
  // OTHERS FOLLOW IT, and the reader may too: what they asked for is on its way already, and is asked again by nobody.
  const theirs = identifyingFolder || done || othersFollow(result, follows) === null ? null : followedByOthersOnly(follows ?? [], result);
  const held = !identifyingFolder && replacesHeld(result);
  const replacing = held && replacementAsked(result);
  // A FILM ASKED FOR WHOSE FOLLOW IS GONE is said where its request stands, in its sheet's words.
  const request = identifyingFolder || done || held || theirs !== null ? null : requestedAlready(result);
  // NOBODY READ WHETHER IT IS ASKED FOR ALREADY: said, and it is not offered as if it were not.
  const unread = !identifyingFolder && !done && !held && !followed && theirs === null && requestUnread(result);
  const journey = request === null ? null : ladderIdOf(request);
  const sheet = identityTarget(result.ids, result.kind);
  return {
    title: result.title,
    meta: resultLine(result),
    blocs: [
      // A FILM THE LIBRARY HOLDS IS SAID HELD, and it is never ADDED again: its act is the
      // replacement, which asks first (`replace-film.ts`) and is offered to an account that may
      // delete from the library. In « identify » mode the result is being ATTACHED to a folder
      // already in hand, so nothing is withheld.
      held ? { type: "note", text: translate("panels.add.ownedFilm") } : null,
      ...(theirs === null ? [] : [{ type: "note" as const, text: held ? translate("panels.follow.followedBy", { names: theirs.names }) : joinNote(theirs.follow, theirs.names) }]),
      // A SERIES THE LIBRARY HOLDS IS SAID HELD TOO, and followed all the same: its follow brings what is missing.
      !identifyingFolder && theirs === null && result.owned && result.kind !== "movie"
        ? { type: "note", text: translate(followed || isAdded(result) ? "panels.add.ownedShowFollowed" : "panels.add.ownedShow") } : null,
      // ONE THE LIBRARY DOES NOT HOLD: every season already out is searched, said before the tap as for a held one.
      !identifyingFolder && !result.owned && result.kind !== "movie" && !done && !followed && theirs === null && !unread && request === null
        ? { type: "note", text: translate("panels.add.unownedShow") } : null,
      unread ? { type: "note", text: translate("screens.media.askWaitsForRead") } : null,
      request === null ? null
        : { type: "note", text: translate("panels.add.requested", { standing: requestWords(request) }) },
      {
        type: "actions",
        actions: [
          ...(may && held && replacementOffered(result) ? [{
            // THE ELLIPSIS PROMISES THE QUESTION: nothing is asked of the server before the
            // confirmation. A replacement already asked is said so, and offered no second time.
            text: translate(replacing ? "panels.add.replacementAsked" : "panels.add.replace"),
            ton: "primary" as const,
            desactive: replacing,
            target: { replace: position },
          }] : []),
          ...(held || unread || (!may && !done && !followed && request === null) ? [] : [{
            // ONE DERIVATION: the add SCREEN draws the same word on its own
            // rows, so `addVerb` answers both (§13).
            text: followed ? followedWords(result)
              : request !== null ? translate("screens.add.alreadyRequested")
              : theirs !== null ? translate("panels.follow.followToo") : addVerb(result),
            // A SPENT ACT WEARS NO « + »: its label already says what was
            // done, and a plus beside the check offers the act again (B-339).
            // The variant draws it disabled; only this producer knows it is
            // spent.
            icone: done || followed || request !== null ? undefined : icons.plus,
            ton: "primary",
            desactive: done || followed || request !== null,
            target: { add: position },
          }]),
          // ITS QUALITY PROFILE, CHOSEN BEFORE IT IS ADDED, while it still may be.
          identifyingFolder || held || unread || theirs !== null || done || followed || request !== null ? null : profileDoor(result, heldRights()),
          // WHERE ITS REQUEST STANDS is one tap away, on the journey its card opens.
          journey === null ? null : { text: translate("panels.follow.seeJourney"), icone: icons.list, target: { journey } },
          // THE SHEET IS THE RESULT'S OWN, by its identifier: a title opened whatever medium of that name the cache
          // held first, or a resolution, at the very moment the screen asks to check which one it is. A result with
          // no identifier has no sheet.
          ...(Object.keys(sheet).length === 0 ? [] : [{
            text: translate("panels.add.seeSheet"),
            icone: icons.eye,
            target: { mediasheet: result.title, ...sheet },
          }]),
        ],
      },
      // ITS CARD CUTS IT after two lines.
      result.overview ? { type: "note", text: result.overview } : null,
    ],
  };
}

// NO `needs`, and it is measured rather than forgotten: the search is keyed on
// the QUERY being typed, so there is no key a boot could ask for. The screen
// that draws the results is mounted whenever this panel can be raised, and
// `window.__searchResults()` is the one derivation of « which search is
// current » — `installSearchLookup`'s own reason, applied to its second reader.
// THE FOLLOWS AND THE QUEUE SAY WHAT IS ASKED ALREADY: moved while it is open, it is drawn again on them. The list it
// names a position of never moves by itself.
registerProducer("add", { produce: addPanel, followsEvents: true, alsoReads: () => [followsQuery(), currentQueueQuery()] });
