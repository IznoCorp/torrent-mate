// The FOLLOW SHEET — the panel a long press on any medium raises.
//
// It is the largest of the ten producers and the one that names the most: a
// medium's state, its seasons, its place in the queue, and everything one may
// do about it. It lives with Acquisitions because that is what makes it change.
//
// CUT IN THREE, ON SUBJECTS: `follow-facts.ts` answers what is TRUE about the
// medium, `follow-actions.ts` what one may DO about it, and this file assembles
// the descriptor. A single module would have been over the 400-line ceiling
// this lot exists to respect, and the cut is taken on a subject rather than on
// a line count — the answer this repository has now taken three times, and
// the one `scripts/frontend_size_ledger.py` states as its own reason for
// being a file of its own.
//
// THE SEASONS BLOCK IS ALREADY REACT and needs nothing:
// `features/media/panel-seasons.tsx` registers `"saisons"`. What this producer
// does is BUILD the descriptor that names it. The name crosses through
// `ui/panel/contract`'s open union, which is not a feature import — invariant 7
// holds.
import i18next from "i18next";
import { heldIdentity, providerAddress } from "../../lib/held-identity";
import { membershipQuery } from "../../lib/membership";
import { sharedQueryClient } from "../../lib/query-client";
import { queueKey } from "../../lib/queue";
import { panel } from "../../lib/shell-doors";
import { completenessQuery, seasonsQuery } from "../../lib/season-rows";
import { keyTitle } from "../../lib/arrival-slots";
import { store } from "../../lib/store-access";
import { registerProducer, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { followFacts, type Follow } from "./follow-facts";
import { primaryAction, secondaryActions } from "./follow-actions";
import { offeredActs } from "./act-rights";
import { reassignAction } from "./reassign";
import { pauseOffer } from "./acquisition-settings";
import { accountQuery, heldRights } from "../../lib/account";
import { isOwn } from "../../lib/rights";
import { acquisitionStatusQuery, followsQuery, incompleteShowsQuery, type AcquisitionStatus } from "./queries";
import { STATUS_TONE, askSentence, fractionMeta, followStatusLabel, nextSearchClock } from "./follow-vocabulary";
import { CLOSED_TONE } from "./closure-markup";
import { AWAITING_ANSWER_TONE } from "./card-markup";

/* The one wait for an identity in progress, stopped by the next one. */
let cancelWaiting: (() => void) | null = null;

/**
 * Puts the follow panel back once a read carrying the medium's identity lands.
 *
 * A PRODUCER READS THE CACHE ONCE, and whether a medium has a sheet is read
 * from its identity — which, for a medium nobody follows, only a LIST read
 * carries. Opened cold (a typed address, a reload), the panel is produced the
 * moment the follows land, and the list holding the medium can land after
 * that: without this, « Voir la fiche » stays missing until the panel is
 * reopened, although the cache holds everything it needs a beat later.
 *
 * THE ROW IS REFRESHED IN PLACE through the panel's own redraw, which runs the
 * producer onto the entry already standing — no history entry is added. It
 * redraws only while the panel on screen is still this one, and it stops
 * waiting as soon as it is not: a panel about another subject owns its own
 * wait, and a closed panel has nothing to put back.
 *
 * Args:
 *     subject: The panel's subject — the medium's title, or a closed tunnel's key.
 */
function redrawOnIdentityArrival(subject: string): void {
  cancelWaiting?.();
  cancelWaiting = null;
  if (sharedQueryClient === undefined) return;
  const title = keyTitle(subject);
  const address = "follow:" + subject;
  const cancel = sharedQueryClient.getQueryCache().subscribe((event) => {
    if (event.type !== "updated" || event.query.state.data === undefined) return;
    const shown = store.read().state.panelDescriptor as PanelDescriptor | undefined;
    const shownNow = panel?.isOpen() === true && shown?.address === address;
    if (shownNow && heldIdentity(title) === null) return;
    const pending = shownNow ? pendingSeasons(title) : null;
    if (pending !== null && sharedQueryClient !== undefined) {
      void sharedQueryClient.prefetchQuery(pending);
      return;
    }
    cancel();
    if (cancelWaiting === cancel) cancelWaiting = null;
    if (shownNow) panel?.redraw();
  });
  cancelWaiting = cancel;
}

/* The one wait for a journey's closure, stopped by the next one. */
let cancelClosureWatch: (() => void) | null = null;

/**
 * Puts the follow panel back once the journey it shows is closed.
 *
 * A PANEL LEFT OPEN WHILE ITS JOURNEY CLOSES (dev audit 2, E5): « Relancer l'étape » on an
 * arrival whose folder left the transit directory closes the journey, the card says « clos », and
 * the panel went on offering « Relancer l'étape » and « Abandonner » under the pill of the rung it
 * had stood on. The identity wait above cannot redraw it — an unidentified folder never gets
 * an identity — so the panel watches the queue itself and redraws, onto the entry already
 * standing, the moment the queue holds a closure for its subject. It asks the facts, never
 * re-derives the closure: the panel a fresh tap opens and this redraw read one derivation.
 *
 * Args:
 *     subject: The panel's subject — the medium's title, or a closed tunnel's key.
 */
function redrawOnClosure(subject: string): void {
  cancelClosureWatch?.();
  cancelClosureWatch = null;
  const client = sharedQueryClient;
  if (client === undefined) return;
  const address = "follow:" + subject;
  const queue = queueKey("")[0];
  const cancel = client.getQueryCache().subscribe((event) => {
    if (event.type !== "updated" || event.query.queryKey[0] !== queue) return;
    const shown = store.read().state.panelDescriptor as PanelDescriptor | undefined;
    // ANOTHER PANEL ON SCREEN: this one is not the reader's any more, and owns no wait.
    if (panel?.isOpen() === true && shown?.address !== address) {
      cancel();
      if (cancelClosureWatch === cancel) cancelClosureWatch = null;
      return;
    }
    if (panel?.isOpen() !== true) return;
    const facts = followFacts(subject, { held: (key) => client.getQueryData(key as unknown[]) as never });
    if (facts?.closure == null) return;
    cancel();
    if (cancelClosureWatch === cancel) cancelClosureWatch = null;
    panel.redraw();
  });
  cancelClosureWatch = cancel;
}

/**
 * The seasons read of a medium, when its identity is known and the read is out.
 *
 * Args:
 *     title: The medium.
 *
 * Returns:
 *     The query to ask for, or null when nothing is out.
 */
function pendingSeasons(title: string): { queryKey: readonly unknown[]; queryFn: () => Promise<unknown> } | null {
  if (sharedQueryClient === undefined) return null;
  const followed = sharedQueryClient.getQueryData<Follow[]>(followsQuery().queryKey) ?? [];
  const follow = followed.find((one) => one.title === title);
  const held = heldIdentity(title);
  const address = providerAddress(follow?.ids ?? held?.ids, follow?.kind ?? held?.kind);
  if (address === null) return null;
  // NEVER ASKED OF A FILM: its seasons address answers 404 `media.not_found`, so only a show is read.
  if (address.kind !== "movie") {
    const query = seasonsQuery(address.provider, address.id, address.kind);
    if (sharedQueryClient.getQueryData(query.queryKey) === undefined) return query;
  }
  // AND A FOLLOW'S COMPLETENESS, which a followed series' season figures read
  // (NE-DOIT-PAS-1): the panel waits for it as it waits for the seasons.
  const completeness = completenessQuery(title);
  const followedHere = followed.some((one) => one.title === title);
  return followedHere && sharedQueryClient.getQueryData(completeness.queryKey) === undefined ? completeness : null;
}

/**
 * Asks for a medium's seasons, and redraws the panel about it when they land.
 *
 * THE IDENTITY IS KNOWN ONLY ONCE THE FOLLOWS HAVE LANDED, so the seasons read
 * cannot be one of the kind's declared needs: it is asked here, the moment the
 * producer knows the address, and the panel is put back in place when it
 * answers — the same redraw an identity's arrival uses, onto the entry already
 * standing.
 *
 * Args:
 *     subject: The panel's subject — the medium's title, or a closed tunnel's key.
 */
function askForSeasons(subject: string): void {
  const query = pendingSeasons(keyTitle(subject));
  if (query === null || sharedQueryClient === undefined) return;
  void sharedQueryClient.prefetchQuery(query);
  redrawOnIdentityArrival(subject);
}

/**
 * Builds a medium's follow panel.
 *
 * Args:
 *     subject: The medium's title, or a closed tunnel's acquisition key.
 *     cache: What the query cache holds.
 *
 * Returns:
 *     The descriptor, or null while the follows have not landed.
 */
function followPanel(subject: string, cache: PanelCache): PanelDescriptor | null {
  const title = keyTitle(subject);
  const facts = followFacts(subject, cache);
  if (facts === null) return null;
  // AND A MEDIUM STILL BEING IDENTIFIED — a queued folder, never a follow since
  // B-366 — waits for its identity to arrive and redraws when it does.
  if (!facts.hasSheet) redrawOnIdentityArrival(subject);
  else if (facts.seasonsPending) askForSeasons(subject);
  // AND A JOURNEY STILL OPEN may close under the panel: see `redrawOnClosure`.
  if (facts.closure === null) redrawOnClosure(subject);
  const translate = i18next.t.bind(i18next);
  const { follow, isFilm, seasons, fraction } = facts;
  // IDENTIFIED is the library's, a follow's or a sheet's identity (see the season note below).
  const identified = facts.hasSheet || facts.inLibrary || facts.isFollowed;
  // A RELEASE NOTHING TYPES says neither: « Film » for a season pack was a claim nothing made (row 529).
  const kind = facts.kindKnown ? translate(isFilm ? "panels.follow.film" : "panels.follow.series") : null;
  // A RELEASE FOUND AND NOT TAKEN is taken at the scheduler's next pass anyway;
  // the sheet says when, beside the act that does it now. The hour is the
  // server's next search, read as the follows' line reads it: none scheduled
  // when it is null, never derived from the cadence.
  const nextSearchAt = cache.held<AcquisitionStatus>(acquisitionStatusQuery.queryKey)?.nextSearch;
  const asks = askSentence(follow, nextSearchAt);
  const taken = facts.toTake
    ? nextSearchAt
      ? translate("panels.follow.foundNextPassAt", { at: nextSearchClock(nextSearchAt) })
      : translate("panels.follow.foundNoNextPass")
    : null;
  // WHAT THIS ACCOUNT IS OFFERED (§ 17): the acts its rights open, on its own
  // acquisition where an act asks that; another account's follow reads, and
  // says it is read-only rather than falling silent.
  const rights = heldRights();
  const primary = offeredActs([primaryAction(facts)], follow, rights);
  const readOnly = follow.requesters !== undefined && !isOwn(follow, rights);
  const pause = pauseOffer(follow, rights);
  return {
    address: "follow:" + subject,
    title: follow.title,
    // A FOLDER WITH NO SHEET wears the folder its card wears — « Dossier » — not initials over a
    // kind's icon the card never showed (dev pass 2026-12-22, N3). The card's own test is « no
    // provider ids » (`mediumCardMarkup`: `medium.ids == null`), which is `hasSheet` here: a
    // followed or library medium with no id wears the folder on its card, so on its panel too.
    poster: {
      t: follow.title,
      k: follow.kind,
      source: follow.poster ?? heldIdentity(title)?.poster,
      ...(facts.hasSheet ? {} : { folder: translate("surfaces.card.folder") }),
    },
    // AN EPISODE COUNT NOBODY HAS is not printed: « Série · — épisodes » said a figure was missing
    // in the place of a sentence. The card's fraction keeps its dash; this line says nothing.
    meta:
      [follow.year ? String(follow.year) : null, kind].filter((part) => part !== null).join(" · ") +
      fractionMeta(fraction),
    // A MEDIUM IN FLIGHT that nobody follows says the rung it stands on.
    // A CLOSED TUNNEL'S « CLOS » in the neutral tone its card's chip wears.
    // AND « INTROUVABLE » in the tone its card's chip wears: one chip, one variant.
    puce: [facts.closure !== null ? CLOSED_TONE
      : facts.plexNotFound && facts.stage !== null ? AWAITING_ANSWER_TONE : STATUS_TONE[follow.status as string],
      facts.stage ?? followStatusLabel(follow)],
    blocs: [
      primary.length ? { type: "actions", actions: primary } : null,
      readOnly ? { type: "note", text: translate("panels.follow.readOnly") } : null,
      facts.isFollowed && pause.note ? { type: "note", text: pause.note } : null,
      taken ? { type: "note", text: taken } : null,
      // WHAT THE FOLLOW'S ASKS SAY, counted per outcome, as its card says it (row 633).
      facts.isFollowed && asks ? { type: "note", text: asks } : null,
      facts.origin ? { type: "note", text: facts.origin } : null,
      // A FILM'S VARIANT draws no seasons and no episodes, not even a note
      // saying it has none (operator, 09-29): it is acquired or it is not.
      isFilm
        ? null
        : seasons.length
          ? { type: "saisons", follow, seasons }
          // « THE CATALOGUE HAS NOT BEEN RETRIEVED YET » PROMISES A READ, and an unidentified
          // folder has no catalogue to read until it is identified (dev audit 2, E5): it says nothing.
          // IDENTIFIED is the library's, a follow's or a sheet's identity — a library series
          // can be held with no provider id the facts read, and it still has a catalogue to read.
          : identified
            ? { type: "note", text: translate("panels.follow.noSeasonData") }
            : null,
      {
        type: "actions",
        secondary: true,
        actions: [
          ...offeredActs(secondaryActions(facts), follow, rights),
          // ITS OWN PAUSE, per requester (round 10 Q6): offered under
          // `acquisition.pause.own`, on a follow the account asked for.
          ...(facts.isFollowed && facts.followKey !== null ? offeredActs([pause.act], follow, rights) : []),
          // « RÉAFFECTER… », on a follow, to whoever holds the right (round 8 Q13 = A).
          facts.isFollowed && facts.followKey !== null && rights.holds("acquisition.reassign") ? reassignAction("follow", follow.title, facts.followKey) : null,
        ],
      },
      // Only a film someone FOLLOWS leaves the list once acquired; one the
      // library already holds is in no list to leave.
      isFilm && facts.isFollowed
        ? { type: "note", text: translate("panels.follow.filmLeavesNote") }
        : null,
    ],
  };
}

registerProducer("follow", {
  produce: followPanel,
  // THE FOLLOWS, AND THE READ THAT CARRIES THE IDENTITY OF A MEDIUM NOBODY
  // FOLLOWS. Without the second, a panel typed onto any page but the
  // Médiathèque waits for an identity nobody asks for: no « Voir la fiche »,
  // owned cells from a threshold, initials for a poster (R176).
  // AND WHAT THE LIBRARY HOLDS OF THIS VERY TITLE: the membership read is
  // exact and per subject, so the kind's needs are a function of it — which
  // takes the follow panel out of the boot's prefill by construction, and its
  // first open about any title goes down the deferred path.
  // AND THE SCHEDULER'S NEXT SEARCH, which names the hour a found release is
  // taken at anyway.
  needs: (subject) => [followsQuery(), incompleteShowsQuery, membershipQuery(keyTitle(subject)), acquisitionStatusQuery,
    accountQuery],
});
