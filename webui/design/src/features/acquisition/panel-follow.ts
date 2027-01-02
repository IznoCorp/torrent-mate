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
import { asMediaKind, heldMedium, providerAddress, type MediaKind } from "../../lib/held-identity";
import { membershipByRefQuery, unidentifiedMembershipQuery, refOfKey } from "../../lib/membership";
import { askFor, sharedQueryClient } from "../../lib/query-client";
import { currentQueueQuery, currentStagingQuery, heldCardWhere, queueKey, servedCardWhere } from "../../lib/queue";
import { timeOfDay } from "../../lib/clock";
import { panel } from "../../lib/shell-doors";
import { asksOf, comingBySeason, comingInAll, completenessQuery, onlyAskedInAll, seasonsQuery, type FollowCompleteness, type SeasonsAnswer } from "../../lib/season-rows";
import { onItsWaySaid } from "../../lib/season-standing";
import { catalogueWords, mediaSheetQuery } from "../../lib/media-sheet";
import { followKeyOf, isOfMedium } from "../../lib/follow-key";
import type { QueueCard } from "../../lib/engine-queue";
import type { DockedPanel } from "../../lib/docked-list";
import { store } from "../../lib/store-access";
import { registerProducer, type Action, type PanelCache, type PanelDescriptor, type PanelNeed } from "../../ui/panel/contract";
import { followFacts, followOf, identityOf, membershipOf, titleTarget, type Follow, type FollowFacts, type MediumTarget } from "./follow-facts";
import { DECISIONS_QUERY } from "./decision-queries";
import { primaryAction, secondaryActions } from "./follow-actions";
import { actOffered, offeredActs } from "./act-rights";
import { requestDropAction } from "./request-drop";
import { episodeSetAsideAction } from "./episode-set-aside";
import { reassignAction, reassignOffered } from "./reassign";
import { pauseOffer } from "./acquisition-settings";
import { joinAct, joinNote } from "./join-follow";
import { followedByOthers, followedWith } from "../../lib/co-followers";
import { folderSubject, mediumAddress, mediumOfSubject } from "../../lib/medium-address";
import { targetOfSubject } from "./medium-address";
import { accountQuery, heldRights } from "../../lib/account";
import { isOwn, type Rights } from "../../lib/rights";
import { acquisitionStatusQuery, followsQuery, incompleteShowsQuery, type AcquisitionStatus } from "./queries";
import { STATUS_TONE, askLine, askSentence, nextSearchSentence, fractionMeta, followStatusLabel, nextEpisodeDay, shownStatus } from "./follow-vocabulary";
import { CLOSED_TONE } from "./closure-markup";
import { AWAITING_ANSWER_TONE, cardSentences, onSchedule, type CardAct } from "./card-markup";
import { reasonInWords } from "../../lib/reasons";
import { notAskedSaid } from "../../lib/not-asked";
import { wholeSeasonSaid } from "../../lib/whole-season";
import { askAgainActs } from "./search-again-act";
import { cardActsFirst } from "./card-acts";
import { followActs } from "./follow-acts";
import { followReasons, followedNote } from "./follow-caption";
import { nowActs } from "./now-acts";
import { setAsideActs, todoActs } from "./todo-acts";
import { splitOnTrigger, triggerOff, type PipelineStatus } from "./trigger-wait";
import { PIPELINE_KEY } from "../../lib/query-keys";
import { tracksSaid } from "../../lib/real-tracks";
import { asksAudio } from "../../lib/reasons";
import { overrideWords } from "../../lib/profile-override";
import { grabFailedSentence, heldPickSentence, refusalSentence, setAsideSentence, unansweredOf, unansweredSentence } from "../../lib/follow-outcome";

/**
 * The panels a reader sees: the one opened over the page, and the one standing beside its list.
 *
 * @returns Their addresses; the one beside its list is seen again as soon as the other closes.
 */
function shownAddresses(): (string | undefined)[] {
  const { state } = store.read();
  const over = panel?.isOpen() === true ? state.panelDescriptor as PanelDescriptor | undefined : undefined;
  const beside = (state.dockedPanel as DockedPanel | null | undefined)?.descriptor;
  return [over, beside].filter((one) => one != null).map((one) => one.address);
}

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
 *     address: The panel's address, as its descriptor writes it.
 *     target: What the panel is about.
 */
function redrawOnIdentityArrival(address: string, target: MediumTarget): void {
  cancelWaiting?.();
  cancelWaiting = null;
  if (sharedQueryClient === undefined) return;
  const cancel = sharedQueryClient.getQueryCache().subscribe((event) => {
    // A READ THAT FAILED IS AN END TOO: the room kept for what it would have brought is given back.
    if (event.type !== "updated" || (event.query.state.data === undefined && event.query.state.status !== "error")) return;
    const shownNow = shownAddresses().includes(address);
    if (shownNow && identityOf(target) == null) return;
    const pending = shownNow ? pendingSeasons(target) : null;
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
 *     address: The panel's address, as its descriptor writes it.
 *     target: What the panel is about.
 */
function redrawOnClosure(address: string, target: MediumTarget): void {
  cancelClosureWatch?.();
  cancelClosureWatch = null;
  const client = sharedQueryClient;
  if (client === undefined) return;
  const queue = queueKey("")[0];
  const cancel = client.getQueryCache().subscribe((event) => {
    if (event.type !== "updated" || event.query.queryKey[0] !== queue) return;
    const shown = shownAddresses();
    // ANOTHER PANEL ON SCREEN: this one is not the reader's any more, and owns no wait.
    if (shown.length > 0 && !shown.includes(address)) {
      cancel();
      if (cancelClosureWatch === cancel) cancelClosureWatch = null;
      return;
    }
    if (shown.length === 0) return;
    const facts = followFacts(target, { held: (key) => client.getQueryData(key as unknown[]) as never });
    if (facts?.closure == null) return;
    cancel();
    if (cancelClosureWatch === cancel) cancelClosureWatch = null;
    panel.redraw();
  });
  cancelClosureWatch = cancel;
}

/** How long a read that failed is left alone, in milliseconds. */
const FAILED_READ_REST_MS = 60_000;

/**
 * Whether a read is still owed: unanswered, and not refused a moment ago.
 *
 * EVERY READ THAT LANDS DRAWS THE PANEL AGAIN, and each drawing asked once more for the one that had just
 * failed: a follow taken away under its open panel was asked its completeness seventeen times in a minute.
 *
 * @param queryKey The read's key.
 * @returns Whether to ask for it.
 */
function stillOwed(queryKey: readonly unknown[]): boolean {
  const asked = sharedQueryClient?.getQueryState(queryKey);
  if (asked?.data !== undefined) return false;
  return asked?.status !== "error" || Date.now() - asked.errorUpdatedAt >= FAILED_READ_REST_MS;
}

/**
 * The seasons read of a medium, when its identity is known and the read is out.
 *
 * Args:
 *     target: What the panel is about.
 *
 * Returns:
 *     The query to ask for, or null when nothing is out.
 */
function pendingSeasons(target: MediumTarget): { queryKey: readonly unknown[]; queryFn: () => Promise<unknown> } | null {
  if (sharedQueryClient === undefined) return null;
  const followed = sharedQueryClient.getQueryData<Follow[]>(followsQuery().queryKey) ?? [];
  const follow = followOf(target, followed);
  const held = identityOf(target);
  const address = providerAddress(follow?.ids ?? held?.ids, follow?.kind ?? held?.kind);
  if (address === null) return null;
  // NEVER ASKED OF A FILM: its seasons and its completeness answer 404 `media.not_found`, at every redraw.
  if (address.kind === "movie") return null;
  const query = seasonsQuery(address.provider, address.id, address.kind);
  if (stillOwed(query.queryKey)) return query;
  // AND A FOLLOW'S COMPLETENESS, which a followed series' season figures read
  // (NE-DOIT-PAS-1): the panel waits for it as it waits for the seasons.
  // UNDER THE FOLLOW'S OWN TITLE, where the facts and the season block read it.
  // NOT OF A FOLLOW TAKEN AWAY since the panel was resolved: the target still carries it, the server answers 404.
  if (follow !== undefined && followed.some((one) => followKeyOf(one) === followKeyOf(follow))) {
    const completeness = completenessQuery(followKeyOf(follow));
    if (stillOwed(completeness.queryKey)) return completeness;
  }
  // AND THE SHEET, FOR A SERIES THOSE READS GAVE NO SEASON (row 786): its catalogue is what the media screen
  // says of the same series, so the panel reads the same source before it says what is known. Asked of the
  // facts, never re-derived: the note this read feeds and the wait for it stand on one derivation.
  const client = sharedQueryClient;
  const facts = followFacts(target, { held: (key) => client.getQueryData(key as unknown[]) as never });
  if (facts === null || facts.isFilm || facts.seasons.length > 0 || facts.catalogue !== null) return null;
  const sheet = mediaSheetQuery(address.provider, address.id, address.kind);
  const asked = client.getQueryState(sheet.queryKey);
  // ASKED ONCE: an answer stands, null included, and a failed read is not asked again by every redraw.
  return asked?.data === undefined && asked?.status !== "error" ? sheet : null;
}

/** What the reads of a follow are addressed by. */
type Followed = { title: string; kind?: string; ids?: Record<string, string | number> | null };

/**
 * What a medium's panel draws beyond its declared needs, known once its follow or its card landed: its seasons, and a
 * follow's completeness. The host reads each again once an event made it stale (`alsoReads`).
 *
 * @param target What the panel is about; null while nothing says it.
 * @param cache What the query cache holds.
 * @returns The reads; none of a film, of a medium with no identity, nor the completeness of a follow taken away.
 */
function seasonReads(target: MediumTarget | null, cache: PanelCache): PanelNeed[] {
  if (target === null) return [];
  const followed = cache.held<Follow[]>(followsQuery().queryKey) ?? [];
  const follow = followOf(target, followed);
  const key = follow === undefined ? null : followKeyOf(follow);
  return readsOf(target, followed.some((one) => key !== null && followKeyOf(one) === key) ? follow : undefined);
}

/**
 * The seasons read of a medium, then its completeness when it is followed.
 *
 * @param target What the panel is about.
 * @param follow The follow that watches it, if one does.
 * @returns The reads; none of a film, nor of a medium with no identity.
 */
function readsOf(target: MediumTarget, follow: Followed | undefined): PanelNeed[] {
  const own = identityOf(target);
  const address = providerAddress(follow?.ids ?? own?.ids, follow?.kind ?? own?.kind);
  if (address === null || address.kind === "movie") return [];
  return [
    seasonsQuery(address.provider, address.id, address.kind),
    ...(follow === undefined ? [] : [completenessQuery(followKeyOf(follow))]),
  ] as PanelNeed[];
}

/** How many episodes a season has, to count seasons by the episodes aired. */
const EPISODES_A_SEASON = 10;

/** How many season rows are expected of a show nothing says a count of. */
const SEASONS_UNSAID = 3;

/**
 * How many season rows the panel keeps the room of while they are read.
 *
 * @param target What the panel is about.
 * @param facts What is known of it.
 * @param cache What the query cache holds.
 * @returns What a read already held counts; else what the follow's aired episodes suggest.
 */
function expectedSeasons(target: MediumTarget, facts: FollowFacts, cache: PanelCache): number {
  const [seasons] = readsOf(target, facts.isFollowed ? facts.follow : undefined);
  const counted = seasons === undefined ? undefined : cache.held<SeasonsAnswer>(seasons.queryKey)?.aired;
  if (counted !== undefined) return Math.max(1, Object.keys(counted).length);
  if (facts.catalogue !== null) return Math.max(1, facts.catalogue.seasons);
  const aired = facts.follow.aired;
  return aired == null || aired === 0 ? SEASONS_UNSAID : Math.ceil(aired / EPISODES_A_SEASON);
}

/**
 * How many episodes of a show are on their way, from the read its panel's seasons are drawn from.
 *
 * @param target What the panel is about.
 * @param follow The follow that watches it, whose completeness counts it; else the seasons read does.
 * @param cache What the query cache holds.
 * @returns The words, what is only asked apart; null for none.
 */
function comingSaid(target: MediumTarget, follow: Followed | undefined, cache: PanelCache): string | null {
  const [seasons, completeness] = readsOf(target, follow);
  const answer = seasons === undefined ? undefined : cache.held<SeasonsAnswer>(seasons.queryKey);
  const counted = completeness !== undefined ? cache.held<FollowCompleteness>(completeness.queryKey) : undefined;
  return onItsWaySaid(comingInAll(comingBySeason(counted, answer)), onlyAskedInAll(asksOf(counted, answer)));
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
 *     address: The panel's address, as its descriptor writes it.
 *     target: What the panel is about.
 */
function askForSeasons(address: string, target: MediumTarget): void {
  const query = pendingSeasons(target);
  if (query === null || sharedQueryClient === undefined) return;
  void sharedQueryClient.prefetchQuery(query);
  redrawOnIdentityArrival(address, target);
}

/**
 * A line as a panel's note.
 *
 * @param text The line.
 * @returns The note, or null for no line.
 */
const noteOf = (text: string | undefined) => (text === undefined ? null : { type: "note" as const, text });

/**
 * The acts the medium's own card asks, whichever list draws it, then those of its follow's row.
 *
 * @param facts What is true about the medium.
 * @param rights What the account may do.
 * @param cache What the query cache holds.
 * @returns The acts offered, in order.
 */
function askedOf(facts: FollowFacts, rights: Rights, cache: PanelCache): CardAct[] {
  const { drawn } = facts;
  return [
    ...(drawn === undefined ? [] : drawn.list === "todo" ? todoActs(drawn.card, rights)
      : drawn.list === "aside" ? setAsideActs(drawn.card, rights)
      : nowActs(drawn.card, cache.held<Follow[]>(followsQuery().queryKey), rights)),
    ...(facts.isFollowed ? followActs(facts.follow as Follow, rights) : []),
  ];
}

/**
 * Whether the medium's card is past its filing: what Plex still checks is in the library already.
 *
 * @param facts What is true about the medium.
 * @returns True once « rangé » is passed.
 */
function filed(facts: FollowFacts): boolean {
  return facts.drawn?.card.ladder?.some((rung) => rung.rung === "shelved" && rung.state === "done") === true;
}

/**
 * What the medium's card says of where it stands, whole: the card itself holds a line or two of it.
 *
 * @param facts What is true about the medium.
 * @param cache What the query cache holds.
 * @returns The sentences; none of a failed step, whose whole reason the panel already says.
 */
function standingNotes(facts: FollowFacts, cache: PanelCache): string[] {
  const card = facts.drawn?.card;
  if (card === undefined || facts.drawn?.list === "aside" || facts.failures.length > 0) return [];
  const off = triggerOff(cache.held<PipelineStatus>(PIPELINE_KEY));
  if (splitOnTrigger([card], off).waiting.length > 0) return [i18next.t(`screens.acquisition.triggerWaitingReason.${off}`)];
  return cardSentences(onSchedule(card, cache.held<AcquisitionStatus>(acquisitionStatusQuery.queryKey)?.nextSearch));
}

/**
 * Whether the medium's card says what its last search met: its sentence then ends with the next search, if it has one.
 *
 * @param facts What is true about the medium.
 * @returns True when it does.
 */
const saysItsSearch = (facts: FollowFacts): boolean =>
  facts.drawn?.list !== "aside" && facts.failures.length === 0 && facts.drawn?.card.foundNothing === true;

/**
 * What the follow's asks say, beside what its card's sentence said.
 *
 * ONE ASK IS THE CARD'S OWN: its sentence holds the count, the cause and the next search. Several are counted. The next
 * search is said here where the card's sentence has none: none is scheduled, or its card holds no date.
 *
 * @param facts What is true about the medium.
 * @param follow The follow.
 * @param fire The scheduler's next fire.
 * @returns The sentence, or null.
 */
function askedNote(facts: FollowFacts, follow: FollowFacts["follow"], fire: string | null | undefined): string | null {
  const counts = follow.askCounts;
  if (!saysItsSearch(facts) || counts === undefined) return askSentence(follow, fire);
  const line = counts.foundNothing + counts.allFiltered + counts.inconclusive + counts.notSearched > 1
    ? askLine(counts, follow.searchRefusals) : null;
  const next = fire == null || facts.drawn?.card.nextSearchAt == null ? nextSearchSentence(follow, fire) : null;
  return [line === null ? null : `${line}.`, next].filter(Boolean).join(" ") || null;
}

/**
 * Whether a medium's card says it is there by its follow alone: what it says of its origin is then who follows it.
 *
 * @param facts What is true about the medium.
 * @returns False when somebody asked for it otherwise.
 */
function followedOnly(facts: FollowFacts): boolean {
  const cards = facts.acquisitionCard === undefined ? [] : [facts.acquisitionCard];
  return cards.flatMap((card) => [...(card.requesters ?? []), card.requester]).every((one) => (one?.via ?? "follow") === "follow");
}

/**
 * Builds a medium's follow panel, about what its address names.
 *
 * Args:
 *     addressed: The address the descriptor writes — the panel's kind and the id it is resolved by — or
 *         what derives it from the facts read.
 *     target: What the panel is about, resolved from that address against the served data.
 *     cache: What the query cache holds.
 *
 * Returns:
 *     The descriptor, or null while the follows have not landed.
 */
function followPanel(
  addressed: string | ((facts: FollowFacts) => string),
  target: MediumTarget,
  cache: PanelCache,
): PanelDescriptor | null {
  const { title } = target;
  const facts = followFacts(target, cache);
  if (facts === null) return null;
  const address = typeof addressed === "string" ? addressed : addressed(facts);
  // AND A MEDIUM STILL BEING IDENTIFIED — a queued folder, never a follow since
  // B-366 — waits for its identity to arrive and redraws when it does.
  // ONLY WHILE IT HAS NONE: an identity held that opens no sheet (an IMDb id alone) waits for nothing, and a wait set
  // again by the redraw it caused never ended: the cache tells the event it is telling to a listener added meanwhile.
  if (!facts.hasSheet && identityOf(target) == null) redrawOnIdentityArrival(address, target);
  // A SERIES WITH NO SEASON TO DRAW asks for its sheet too, once: see `pendingSeasons`.
  else if (facts.hasSheet && (facts.seasonsPending
    || (!facts.isFilm && facts.seasons.length === 0 && facts.catalogue === null)))
    askForSeasons(address, target);
  // AND A JOURNEY STILL OPEN may close under the panel: see `redrawOnClosure`.
  if (facts.closure === null) redrawOnClosure(address, target);
  const translate = i18next.t.bind(i18next);
  const { follow, isFilm, seasons, fraction } = facts;
  // WHAT COMES, beside what is held: from the read the panel's seasons are drawn from, as the follow's card says it.
  const coming = isFilm ? null : comingSaid(target, facts.isFollowed ? facts.follow : undefined, cache);
  // IDENTIFIED is the library's, a follow's or a sheet's identity (see the season note below).
  const identified = facts.hasSheet || facts.inLibrary || facts.isFollowed;
  // A RELEASE NOTHING TYPES says neither: « Film » for a season pack was a claim nothing made (row 529).
  const kind = facts.kindKnown ? translate(isFilm ? "panels.follow.film" : "panels.follow.series") : null;
  // A RELEASE FOUND AND NOT TAKEN is taken at the scheduler's next pass anyway;
  // the sheet says when, beside the act that does it now. The hour is the
  // server's next search, read as the follows' line reads it: none scheduled
  // when it is null, never derived from the cadence.
  const nextSearchAt = cache.held<AcquisitionStatus>(acquisitionStatusQuery.queryKey)?.nextSearch;
  // A FILM AWAITED SAYS ITS RELEASE, paused or not, though no ask of it is counted yet.
  const awaited = follow.releaseDate != null || (follow.releaseUndated === true && follow.status === "disabled");
  const standing = standingNotes(facts, cache);
  // NOTHING SEARCHES WHAT CANNOT BE READ: no count of asks nor next search is said over it.
  const unreadable = follow.criteriaUnreadable === true || facts.criteriaUnreadable === true;
  const asks = unreadable ? null
    : askedNote(facts, follow, nextSearchAt) ?? (awaited ? nextSearchSentence(follow, nextSearchAt) : null);
  const nextEpisode = nextEpisodeDay(follow);
  const setAside = setAsideSentence(follow, translate);
  const unanswered = unansweredSentence(
    unansweredOf(facts.isFollowed ? follow : null, facts.acquisitionCard === undefined ? [] : [facts.acquisitionCard]), translate);
  // WHAT REFUSED EVERY RELEASE, in its card's own sentence: the panel the card opens offered the way out and not why.
  const refused = follow.status === "pending" && !facts.toTake ? refusalSentence(follow, translate) : null;
  const taken = facts.toTake
    ? nextSearchAt
      ? translate("panels.follow.foundNextPassAt", { at: timeOfDay(Date.parse(nextSearchAt) / 1000) })
      : translate("panels.follow.foundNoNextPass")
    : null;
  // WHAT THIS ACCOUNT IS OFFERED (§ 17): the acts its rights open, on its own
  // acquisition where an act asks that; another account's follow reads, and
  // says it is read-only rather than falling silent.
  const rights = heldRights();
  // NO PRIMARY ACT ON A LIBRARY FOLDER either: see its secondary acts below.
  const primary = target.libraryFolder !== undefined ? [] : offeredActs([primaryAction(facts, rights)], follow, rights);
  const readOnly = follow.requesters !== undefined && !isOwn(follow, rights);
  const theirs = facts.isFollowed ? followedByOthers(follow, rights) : null;
  // OTHERS FOLLOW IT, with the account or without it: a note of this panel names them.
  const named = facts.isFollowed && (theirs !== null || followedWith(follow, rights) !== null);
  const join = theirs === null ? [] : offeredActs([joinAct(follow as Follow)], follow, rights)
    .map((act) => (act === null || primary.length > 0 ? act : { ...act, ton: "primary" as const }));
  // A LIBRARY FOLDER'S PANEL OFFERS NO ACT (auditor, 2026-12-23): each would be addressed by the title
  // alone — « Re-scraper » by whatever identity that title names elsewhere, « Supprimer » by no identity
  // at all — so none ships until the contract serves the folder an id (row 704).
  const further = target.libraryFolder !== undefined ? [] : [
    ...offeredActs(secondaryActions(facts), follow, rights),
    // « ABANDONNER LA DEMANDE »: a one-off its asker may drop, nothing grabbed.
    ...offeredActs([requestDropAction(facts.acquisitionCard, follow.title, rights.id)], follow, rights),
    // « NE PLUS ATTENDRE CET ÉPISODE »: a followed show's episode never filed.
    ...offeredActs([episodeSetAsideAction(facts.acquisitionCard, follow.title)], follow, rights),
    // « RÉAFFECTER… », on a follow, to whoever holds the right (round 8 Q13 = A).
    facts.isFollowed && facts.followKey !== null && rights.holds("acquisition.reassign") && reassignOffered(cache, facts.followKey, asMediaKind(facts.follow.kind)) ? reassignAction("follow", facts.followKey, facts.follow.kind) : null,
  ];
  // ANOTHER FILM THAN THE ONE ASKED FOR, of this card or of this request: it is asked again from here.
  const askedAgain = [...askAgainActs(facts.acquisitionCard?.askedFor, facts.acquisitionCard?.askedForIds),
    ...(follow.answeredBy === undefined ? [] : askAgainActs(follow.title, follow.ids))];
  // WHAT THE CARD ASKS COMES FIRST (the operator, 2027-01-01): no act stands on the card, and its panel leads with them.
  const held = (acts: readonly (Action | null)[]) => acts.filter((act) => act !== null);
  const { first: [lead, ...beside], others } = cardActsFirst(
    target.libraryFolder !== undefined ? [] : askedOf(facts, rights, cache), held([...askedAgain, ...primary, ...join]), held(further));
  const pause = pauseOffer(follow, rights);
  const notAsked = notAskedSaid(facts.acquisitionCard?.kind, facts.acquisitionCard?.askedFor);
  const wholeSeason = wholeSeasonSaid(facts.acquisitionCard);
  const tracks = tracksSaid(facts.acquisitionCard?.tracksRead, asksAudio(facts.acquisitionCard?.failedReason));
  const descriptor: PanelDescriptor = {
    address,
    title: follow.title,
    // A FOLDER WITH NO SHEET wears the folder its card wears — « Dossier » — not initials over a
    // kind's icon the card never showed (dev pass 2026-12-22, N3). The card's own test is « no
    // provider ids » (`mediumCardMarkup`: `medium.ids == null`), which is `hasSheet` here: a
    // followed or library medium with no id wears the folder on its card, so on its panel too.
    poster: {
      t: follow.title,
      k: follow.kind,
      source: follow.poster ?? identityOf(target)?.poster ?? target.card?.poster,
      ...(facts.hasSheet ? {} : { folder: translate("surfaces.card.folder") }),
    },
    // AN EPISODE COUNT NOBODY HAS is not printed: « Série · — épisodes » said a figure was missing
    // in the place of a sentence. The card's fraction keeps its dash; this line says nothing.
    meta:
      [follow.year ? String(follow.year) : null, kind].filter((part) => part !== null).join(" · ") +
      fractionMeta(fraction) +
      (coming === null ? "" : " · " + coming),
    // A MEDIUM IN FLIGHT that nobody follows says the rung it stands on.
    // A CLOSED TUNNEL'S « CLOS » in the neutral tone its card's chip wears.
    // AND « INTROUVABLE » in the tone its card's chip wears: one chip, one variant.
    // A LIBRARY FOLDER WEARS NO STATUS: its row serves none (the auditor's round 2 on torrent-mate#1416, point 5).
    // A DOWNLOAD THE TRIAGE LEAVES ALONE wears the same neutral tone: nothing is under way for it.
    // NOR A MEDIUM NOTHING SAYS ANYTHING OF: neither followed, nor on its way, nor held, it wore « Acquis ».
    puce: target.libraryFolder !== undefined || !facts.statusKnown ? null : [facts.ended || facts.triageWait != null ? CLOSED_TONE
      : facts.plexNotFound && facts.stage !== null ? AWAITING_ANSWER_TONE
      : facts.stageStopped === true && facts.stage !== null ? "danger" : STATUS_TONE[shownStatus(follow)],
      // A FOLLOW'S JOURNEY HELD UP IS NOT « en cours »: the chip says what holds it, over the sentence below.
      facts.stage ?? (facts.heldUp !== null && follow.status === "acquiring"
        ? translate(`surfaces.ladder.causeShort.${facts.heldUp}`) : followStatusLabel(follow))],
    blocs: [
      // A CARD STOPPED ON A FAILED STEP SAYS WHY IN FULL, above the acts that answer it (row 949): its card says the step
      // and a short cause; this panel, which its body opens, says each whole sentence with its way out, one note each.
      // A DOWNLOAD COMPLETE THE TRIAGE LEAVES ALONE SAYS WHY, FIRST, in its card's own sentence: the media sheet's
      // « Voir pourquoi elle n'est pas rangée » opens this panel, which owes the reason it promises.
      ...(facts.triageWait == null ? []
        : [{ type: "note" as const, text: translate(`surfaces.ladder.reasons.${facts.triageWait}`) }]),
      // A JOURNEY HELD UP SAYS BY WHAT, in its card's own sentence: the pipeline's pause, or its folder held.
      ...(facts.heldUp == null ? []
        : [{ type: "note" as const, text: translate(`surfaces.ladder.reasons.${facts.heldUp}`) }]),
      // ANOTHER FILM THAN THE ONE ASKED FOR WAS TAKEN: its card's own sentence, before any act.
      ...(facts.acquisitionCard?.takenInstead === undefined ? [] : [{
        type: "note" as const, text: translate("surfaces.card.takenInstead", { taken: facts.acquisitionCard.takenInstead }),
      }]),
      // A SEASON THE ENGINE ASKED WHOLE: its card's own sentence, with its size.
      ...(wholeSeason === null ? [] : [{ type: "note" as const, text: wholeSeason }]),
      // THE MEDIUM IDENTIFIED IS NOT THE ONE ASKED FOR: its card's own sentence.
      ...(notAsked === null ? [] : [{ type: "note" as const, text: notAsked }]),
      // ANOTHER FILM CAME FOR THIS REQUEST: its card's own sentence.
      ...(follow.answeredBy === undefined ? [] : [
        { type: "note" as const, text: translate("screens.acquisition.answeredBy", { other: follow.answeredBy }) },
      ]),
      // WHAT ITS FILES REALLY HOLD, in its card's own sentence.
      ...(tracks === null ? [] : [{ type: "note" as const, text: tracks }]),
      // ITS FOLDER IS NOT ITS ALONE: every episode there is named, before any act on it.
      ...(facts.acquisitionCard?.folderHolds === undefined ? [] : [{
        type: "note" as const, text: translate("surfaces.card.folderHolds", { held: facts.acquisitionCard.folderHolds.join(", ") }),
      }]),
      // WHAT ITS SCRAPE LEFT FOR A PERSON, each in its whole sentence: the files are named here.
      ...(facts.acquisitionCard?.remarks ?? []).map((one) => ({ type: "note" as const, text: reasonInWords(one) })),
      ...facts.failures.map((text) => ({ type: "note" as const, text })),
      lead === undefined ? null : { type: "actions", actions: [lead, ...beside] },
      // WHAT « SUIVRE » BRINGS TO A SERIES, held in part or not at all, in the words of the search result's own panel.
      primary[0]?.target?.follow !== undefined && !isFilm
        ? { type: "note", text: translate(facts.inLibrary ? "panels.add.ownedShow" : "panels.add.unownedShow") } : null,
      // A DOUBT IS SAID HERE ALONE: its tile and its card leave their line to the role.
      target.possessionUnknown === true && !facts.inLibrary ? { type: "note", text: translate("panels.follow.possessionUnknown") } : null,
      // OTHERS FOLLOW IT, AND THE ACCOUNT MAY TOO: who they are, what following it does.
      theirs === null ? null : { type: "note", text: joinNote(follow, theirs) },
      readOnly ? { type: "note", text: translate("panels.follow.readOnly") } : null,
      facts.isFollowed && pause.note ? { type: "note", text: pause.note } : null,
      taken ? { type: "note", text: taken } : null,
      // THE RELEASE HE PICKED WAS NOT TAKEN, AND WHY: the card's own sentence.
      // ITS SAVED SETTINGS CANNOT BE READ: its card's own sentence.
      unreadable && !standing.includes(translate("surfaces.card.criteriaUnreadable"))
        ? { type: "note", text: translate("surfaces.card.criteriaUnreadable") } : null,
      follow.pickHeld ? { type: "note", text: heldPickSentence(follow.pickHeld, i18next.t) ?? "" } : null,
      follow.grabFailed ? { type: "note", text: grabFailedSentence(follow.grabFailed, i18next.t) ?? "" } : null,
      // WHAT THE SEARCH THAT TOOK A RELEASE REFUSED BESIDE IT: the size ceiling, a freeleech-only tracker.
      facts.isFollowed && setAside ? { type: "note", text: setAside } : null,
      // A TRACKER THAT DID NOT ANSWER THE SEARCH THAT CHOSE: the release is taken all the same, and it is said.
      unanswered ? { type: "note", text: unanswered } : null,
      // A FILM'S FOLLOW UNDER A REPLACEMENT SAYS SO: the copy in place stays until the new one is filed, then it is gone.
      follow.replacing === true ? { type: "note", text: translate(filed(facts) ? "panels.journey.replaced" : "panels.follow.replacing") } : null,
      // WHAT IT ALONE CHANGES IN THE PROFILE, in full: its card says « Profil adapté ».
      follow.profileOverride === undefined ? null : { type: "note",
        text: translate("panels.follow.profileOverride", { changes: overrideWords(follow.profileOverride, i18next.t) }) },
      // THE EXCEPTION ASKED FOR IT ALONE, in full: its card says « VOSTFR acceptée ».
      follow.subtitlesAccepted === true ? { type: "note", text: translate("panels.follow.subtitlesAccepted") } : null,
      // WHAT IS HELD AND THE FRACTION DOES NOT COUNT, said apart (row 754, § 13): files past the catalogue or with no
      // air date. The sheet's « Hors catalogue ou sans date » line, in the panel's words.
      !isFilm && facts.apart > 0 ? { type: "note", grows: true, text: translate("panels.follow.apart", { count: facts.apart }) } : null,
      // WHAT THE FOLLOW'S ASKS SAY, counted per outcome, as its card says it (row 633).
      facts.isFollowed && refused && ![asks, ...standing].some((text) => text?.includes(refused)) ? { type: "note", text: `${refused}.` } : null,
      facts.isFollowed && asks ? { type: "note", text: asks } : null,
      // WHEN THE NEXT EPISODE AIRS, in its card's own date.
      facts.isFollowed && nextEpisode !== null ? { type: "note", text: translate("panels.follow.nextEpisode", { date: nextEpisode }) } : null,
      // WHO FOLLOWS IT IS SAID ONCE, above or below: its card's own line adds who asked for it otherwise.
      facts.origin && !(named && followedOnly(facts)) ? { type: "note", text: facts.origin } : null,
      // WHO FOLLOWS IT SINCE WHEN, whole where its row cuts it.
      facts.isFollowed ? noteOf(followedNote(facts.follow as Follow, rights, theirs !== null)) : null,
      // A FILM'S VARIANT draws no seasons and no episodes, not even a note
      // saying it has none (operator, 09-29): it is acquired or it is not.
      isFilm
        ? null
        : seasons.length
          ? { type: "saisons", follow, seasons, grows: true }
          // STILL BEING READ: their room, never « aucune donnée », which an answer alone may say. // french-ok: the UI's words
          : pendingSeasons(target) !== null
            ? { type: "saisonsAwaited", rows: expectedSeasons(target, facts, cache), grows: true }
          // « THE CATALOGUE HAS NOT BEEN RETRIEVED YET » PROMISES A READ, and an unidentified
          // folder has no catalogue to read until it is identified (dev audit 2, E5): it says nothing.
          // IDENTIFIED is the library's, a follow's or a sheet's identity — a library series
          // can be held with no provider id the facts read, and it still has a catalogue to read.
          // AND IT SAYS WHAT THE SHEET SAYS (row 786): where the sheet's catalogue is held, its seasons and
          // episodes in the sheet's own words — never « pas encore récupéré » beside a sheet that counts them.
          : identified
            ? {
                type: "note",
                grows: true,
                text: facts.catalogue !== null && !facts.seasonsPending
                  ? translate("panels.follow.catalogueAiredUnknown", { catalogue: catalogueWords(facts.catalogue) })
                  : translate("panels.follow.noSeasonData"),
              }
            : null,
      others.length === 0 ? null : { type: "actions", secondary: true, actions: others },
      // Only a film someone FOLLOWS leaves the list once acquired; one the
      // library already holds is in no list to leave.
      isFilm && facts.isFollowed
        ? { type: "note", text: translate("panels.follow.filmLeavesNote") }
        : null,
    ],
  };
  // EACH SENTENCE ONCE: what a note above already says in the same words is not said again.
  const said = (descriptor.blocs ?? []).flatMap((one) => (one?.type === "note" && typeof one.text === "string" ? [one.text] : []));
  // AND WHY ITS FOLLOW WAITS, whole: its row cuts it after a line.
  const reasons = !facts.isFollowed || saysItsSearch(facts) ? [] : followReasons(facts.follow as Follow, nextSearchAt, facts.toTake);
  const missing = [...new Set([...standing, ...reasons])].filter((text) => !said.some((one) => one.includes(text)));
  return { ...descriptor, blocs: [...missing.map((text) => ({ type: "note" as const, text })), ...(descriptor.blocs ?? [])] };
}

/**
 * What every follow panel reads, whatever its address: the incomplete shows, the next search, the account,
 * the decisions. Asked when a panel opens, never at the module's load.
 *
 * Returns:
 *     The needs.
 */
function sharedNeeds(): PanelNeed[] {
  return [incompleteShowsQuery, acquisitionStatusQuery, accountQuery, DECISIONS_QUERY];
}

/**
 * Whether the membership a card's panel states is held, for the card as it is served now.
 *
 * Args:
 *     which: What tells the card its address names.
 *
 * Returns:
 *     True when it is held, and when no held answer serves the card: there is then no membership to ask for.
 */
function membershipHeld(which: (card: QueueCard) => boolean): boolean {
  const client = sharedQueryClient;
  if (client === undefined) return true;
  const card = heldCardWhere((key) => client.getQueryData(key as unknown[]), which);
  return card === undefined || client.getQueryData(membershipOf({ title: card.title, own: which, card }).queryKey) !== undefined;
}

/**
 * A read that lands the card a panel's subject names, and the membership of its medium.
 *
 * THE MEDIUM IS KNOWN ONLY ONCE THE CARD IS SERVED, so the membership read cannot be a fixed need:
 * this read resolves the id against the served answer it names, then asks the membership of what it
 * found. The producer itself resolves again from the cache, never from this answer.
 *
 * Args:
 *     key: The read's cache key, the address it resolves.
 *     which: What tells the card the id names.
 *
 * Returns:
 *     The need.
 */
function cardNeed(key: readonly unknown[], which: (card: QueueCard) => boolean): PanelNeed {
  return {
    queryKey: ["panel-subject", ...key],
    queryFn: async () => {
      const card = await servedCardWhere(which);
      if (card === undefined) return null;
      const query: PanelNeed = membershipOf({ title: card.title, own: which, card });
      await sharedQueryClient?.ensureQueryData(query);
      return card.title;
    },
    // AN ID NO SERVED ANSWER CARRIED YET IS ASKED AGAIN at the next open (the auditor's round 2 on
    // torrent-mate#1416, answer b): a null kept for the session left the card served later unopenable, its title's
    // membership never asked. A resolved title stands, as every read does until a mutation moves it — SO LONG AS THE
    // MEMBERSHIP OF THE CARD SERVED NOW IS HELD: a card identified since, or retitled, is another medium's question,
    // and its panel opened no more.
    staleTime: (query) => (query.state.data === null || !membershipHeld(which) ? 0 : Infinity),
  };
}

/**
 * The served follow a follow key names (`follow:<provider>:<providerId>`, the contract's key, served-state P2).
 *
 * Args:
 *     key: The follow's key.
 *     followed: The follows held.
 *     kind: The medium's kind, where the caller knows it: a film and a show can share a key.
 *
 * Returns:
 *     The follow, or undefined where none carries that key.
 */
function followOfKey(key: string, followed: readonly Follow[] | undefined, kind: MediaKind | null = null): Follow | undefined {
  return followed?.find((one) => isOfMedium(one, key, kind));
}

/**
 * The target a follow key names: that follow, and every card of its medium by the same key.
 *
 * Args:
 *     key: The follow's key.
 *     cache: What the query cache holds.
 *
 * Returns:
 *     The target, or null where no held follow carries that key.
 */
function followTarget(key: string, cache: PanelCache): MediumTarget | null {
  const follow = followOfKey(key, cache.held<Follow[]>(followsQuery().queryKey));
  return follow === undefined ? null : { title: follow.title, follow, own: (card) => isOfMedium(card, key, asMediaKind(follow.kind)) };
}

/** The three kinds a card's own panel is addressed by, each with the id it reads off the card. */
const CARD_KINDS = {
  journey: (id: string) => (card: QueueCard) => card.journeyId === id,
  acquisition: (id: string) => (card: QueueCard) => card.acquisitionId === id,
  dossier: (id: string) => (card: QueueCard) => card.mediaId === id,
} as const;

/**
 * The target a card's id names: that card alone, and its medium's follow by its key, never by its title.
 *
 * Args:
 *     which: The id the address carries, as a predicate on a card.
 *     cache: What the query cache holds.
 *
 * Returns:
 *     The target, or null where no held card serves that id.
 */
function cardTarget(which: (card: QueueCard) => boolean, cache: PanelCache): MediumTarget | null {
  const card = heldCardWhere(cache.held, which);
  if (card === undefined) return null;
  const key = followKeyOf(card);
  const follow = key === null ? null : followOfKey(key, cache.held<Follow[]>(followsQuery().queryKey), asMediaKind(card.kind)) ?? null;
  // A LIVE CARD'S PANEL IS ITS OWN: the closed tunnel sharing its acquisition's id is no card of it (`liveFirst`).
  const own = card.closure == null ? (one: QueueCard) => which(one) && one.closure == null : which;
  return { title: card.title, card, own, follow };
}

registerProducer("follow", {
  // A VERDICT THAT LANDS WHILE THE PANEL IS OPEN IS DRAWN: reopened after the quality screen, it stayed on
  // « Vérification en cours » though the server had answered.
  followsEvents: true,
  produce: (key, cache) => {
    const target = followTarget(key, cache);
    return target === null ? null : followPanel("follow:" + key, target, cache);
  },
  alsoReads: (key, cache) => seasonReads(followTarget(key, cache), cache),
  // THE FOLLOWS, AND THE MEMBERSHIP OF THE MEDIUM THE KEY NAMES — exact, so the kind's needs are a
  // function of the subject, which takes the panel out of the boot's prefill by construction.
  // AND THE SCHEDULER'S NEXT SEARCH, which names the hour a found release is taken at anyway.
  // AND THE QUEUE AND THE STAGING its cards are served in: the journey « Voir le parcours » opens is a card's.
  needs: (key) => {
    const ref = refOfKey(key);
    return [followsQuery(), currentQueueQuery(), currentStagingQuery(), ...sharedNeeds(),
      ...(ref === null ? [] : [membershipByRefQuery(ref)])];
  },
  // HELD WHEN A SERVED FOLLOW CARRIES THE KEY: never a title, which no longer opens a follow (ruling).
  holds: (key, cache) => {
    const followed = cache.held<Follow[]>(followsQuery().queryKey);
    if (followed === undefined) askFor([followsQuery()]);
    return followOfKey(key, followed) !== undefined;
  },
});

/** The library listing's read, every listing the cache holds whatever its question. */
const LIBRARY_LISTING = "/api/v1/library/items";

/** A page of the library listing, as its infinite read holds it. */
type LibraryListing = {
  pages?: { items?: { title: string; ids?: Record<string, string | number> | null; kind?: string | null; year?: number | null }[] }[];
};

/**
 * The target of a library folder's `dossier:` panel, named by the folder's kind and identifier (`folderSubject`).
 *
 * A library card that names no sheet (no TVDB nor TMDB id: the card's own test) addresses it; a staged card is never
 * resolved here, its `mediaId` resolves it first. TWO FOLDERS UNDER ONE IDENTIFIER OPEN NO FOLDER'S PANEL: nothing says
 * which one was tapped, and opening the first would act on a folder the operator did not touch. The panel SAYS so
 * instead. Counted within each listing held — a listing holds a row once, and the same row stands in every listing
 * that matches it.
 *
 * Args:
 *     subject: The folder's address.
 *
 * Returns:
 *     The target — its words, no card, no follow — « ambiguous » where a listing holds two folders of that
 *     identifier, or null where none holds one.
 */
function libraryFolderTarget(subject: string): MediumTarget | "ambiguous" | null {
  const listings = sharedQueryClient?.getQueryCache().findAll({ queryKey: [LIBRARY_LISTING] }) ?? [];
  const folders = listings.map((listing) =>
    ((listing.state.data as LibraryListing | undefined)?.pages ?? [])
      .flatMap((page) => page.items ?? [])
      .filter((row) => folderSubject(row) === subject && providerAddress(row.ids, row.kind) === null));
  const most = Math.max(0, ...folders.map((rows) => rows.length));
  if (most > 1) return "ambiguous";
  const row = folders.find((rows) => rows.length === 1)?.[0];
  if (row === undefined) return null;
  const title = row.title;
  // NO CARD IS A LIBRARY FOLDER'S: none of a same-titled staged card's facts or acts are read for it. ITS WORDS
  // ARE ITS ROW'S: its kind and its year, never a same-titled follow's or incomplete show's.
  return { title, own: () => false, follow: null, libraryFolder: { kind: row.kind ?? null, year: row.year ?? null } };
}

/**
 * The title the listings held draw a folder's address under.
 *
 * @param subject The folder's address.
 * @returns Its title; the address itself where no listing holds it.
 */
function libraryFolderTitle(subject: string): string {
  const rows = (sharedQueryClient?.getQueryCache().findAll({ queryKey: [LIBRARY_LISTING] }) ?? []).flatMap((listing) =>
    ((listing.state.data as LibraryListing | undefined)?.pages ?? []).flatMap((page) => page.items ?? []));
  return rows.find((row) => folderSubject(row) === subject)?.title ?? subject;
}

/**
 * The panel two library folders under one identifier open: it says which question the address cannot answer, and
 * offers nothing — no act can be addressed by what two folders share. TRANSIENT: no address, nothing to reopen.
 *
 * Args:
 *     title: The title the two folders share.
 *
 * Returns:
 *     The descriptor.
 */
function ambiguousFolderPanel(title: string): PanelDescriptor {
  return {
    title,
    poster: { t: title, folder: i18next.t("surfaces.card.folder") },
    blocs: [{ type: "note", text: i18next.t("panels.follow.folderAmbiguous") }],
  };
}

for (const [kind, which] of Object.entries(CARD_KINDS)) {
  registerProducer(kind, {
    followsEvents: true,
    produce: (id, cache) => {
      const target = cardTarget(which(id), cache);
      if (target !== null) return followPanel(`${kind}:${id}`, target, cache);
      // A STAGED CARD ALWAYS RESOLVES BY ITS `mediaId`, above: the title is read only where none serves it.
      const folder = kind === "dossier" ? libraryFolderTarget(id) : null;
      if (folder === "ambiguous") return ambiguousFolderPanel(libraryFolderTitle(id));
      return folder === null ? null : followPanel(`${kind}:${id}`, folder, cache);
    },
    alsoReads: (id, cache) => seasonReads(cardTarget(which(id), cache), cache),
    // THE QUEUE AND THE STAGING the card is served in, and the membership of the title it names.
    needs: (id) => [followsQuery(), currentQueueQuery(), currentStagingQuery(), ...sharedNeeds(),
      cardNeed([kind, id], which(id))],
    // HELD WHEN A SERVED CARD CARRIES THE ID.
    holds: (id, cache) => {
      if (cache.held(currentQueueQuery().queryKey) === undefined || cache.held(currentStagingQuery().queryKey) === undefined)
        askFor([currentQueueQuery(), currentStagingQuery(), followsQuery()]);
      return heldCardWhere(cache.held, which(id)) !== undefined;
    },
  });
}

/**
 * The target a medium's subject names, its follow with it.
 *
 * Args:
 *     subject: The medium, by its kind and provider id, or by its title where nothing identifies it.
 *     cache: What the query cache holds.
 *
 * Returns:
 *     The target, or null where nothing held says the medium.
 */
function mediumTarget(subject: string, cache: PanelCache): MediumTarget | null {
  return mediumOfSubject(subject) === null
    ? titleTarget(subject)
    : targetOfSubject(subject, cache.held<Follow[]>(followsQuery().queryKey), cache);
}

registerProducer("media", {
  followsEvents: true,
  alsoReads: (subject, cache) => seasonReads(mediumTarget(subject, cache), cache),
  // A MEDIUM NAMED BY ITS KIND AND PROVIDER ID (`lib/medium-address.ts`) — a library card, a follows tile — and,
  // where a card serves no id at all, by its title. ITS ADDRESS IS ITS FOLLOW'S where it shows a served follow,
  // else its medium's: a reload reopens exactly what was drawn.
  produce: (subject, cache) => {
    const target = mediumTarget(subject, cache);
    return target === null ? null : followPanel(
      (facts) => {
        const key = facts.isFollowed ? followKeyOf(facts.follow) : null;
        return key === null ? mediumAddress(target.title, identityOf(target)) : "follow:" + key;
      },
      target,
      cache,
    );
  },
  // THE FOLLOWS, AND THE READ THAT CARRIES THE IDENTITY OF A MEDIUM NOBODY
  // FOLLOWS. Without the second, a panel typed onto any page but the
  // Médiathèque waits for an identity nobody asks for: no « Voir la fiche »,
  // owned cells from a threshold, initials for a poster (R176).
  // AND WHAT THE LIBRARY HOLDS OF THIS VERY MEDIUM: the membership read is
  // exact and per subject, so the kind's needs are a function of it — which
  // takes the follow panel out of the boot's prefill by construction, and its
  // first open about any medium goes down the deferred path.
  // AND ITS SHEET, which says its title where no list held does (a reload).
  needs: (subject) => {
    const named = mediumOfSubject(subject);
    const ref = named === null ? null : refOfKey(`${named.provider}:${named.id}`);
    return [followsQuery(), currentQueueQuery(), currentStagingQuery(), ...sharedNeeds(),
      ...(named === null || ref === null ? [unidentifiedMembershipQuery()] : [
        membershipByRefQuery(ref),
        ...(heldMedium(named) === null ? [mediaSheetQuery(named.provider, named.id, named.kind)] : []),
      ])];
  },
  // HELD ONCE A LIST OR ITS SHEET SAYS IT, for an address of ids; a title is held by no address (ruling).
  holds: (subject, cache) => targetOfSubject(subject, undefined, cache) !== null,
  // THE FOLLOW IT DRAWS, OR THE CARD: the medium itself stays known after them, by the library or its sheet.
  names: (subject, cache) => {
    const target = mediumTarget(subject, cache);
    if (target === null) return null;
    const follow = followOf(target, cache.held<Follow[]>(followsQuery().queryKey) ?? []);
    return follow !== undefined ? followKeyOf(follow) ?? follow.title : heldCardWhere(cache.held, target.own)?.title ?? null;
  },
});
