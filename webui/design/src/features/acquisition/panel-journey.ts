// The journey sheet — the TUNNEL as the operator sees it (§20).
//
// It lives with Acquisitions because a journey is one acquisition's own
// history: what was taken, when, and where it has got to. §20 says a blocked
// tunnel « reprend là où il s'est arrêté, par l'opérateur », and the two verbs
// that do the resuming are offered here — `features/acquisition/journey-verbs.ts`
// does them. This header used to say they « belong to the lot that wires the
// tunnel's verbs »; that lot is this one and the sentence has stopped being
// true.
//
// ITS STEPS COME FROM THE LAYER, not from a literal inside the function. The
// engine's producer carried the five stages inline; the mock layer already
// answered them at `/api/v1/acquisition/journeys/{infoHash}` and nothing called
// it. That fixture dies here, which is what D5 asks of every producer that
// moves.
//
// A PER-SUBJECT READ, so its need is a FUNCTION of the subject: a journey is
// read per medium and a boot cannot know which one will be asked for.
import { asMediaKind } from "../../lib/held-identity";
import { dayOf, momentOf, runningSince, stampOf } from "../../lib/clock";
import { currentRung } from "../../lib/current-rung";
import { heldAcquisition, offeredActs } from "./act-rights";
import { reassignAction, reassignOffered } from "./reassign";
import { askRemoved, requestDropAction } from "./request-drop";
import { episodeSetAsideAction } from "./episode-set-aside";
import { shelvedSteps } from "./shelved-steps";
import { JOURNEY_ID, carriedId, idOffered } from "../../lib/act-ids";
import { followKeyOf } from "../../lib/follow-key";
import { accountQuery, heldRights } from "../../lib/account";
import { isOwn } from "../../lib/rights";
import { icons } from "../../lib/shell-doors";
import i18next from "i18next";
import { registerProducer, type Action, type PanelCache, type PanelDescriptor, type PanelNeed } from "../../ui/panel/contract";
import { askFor, isRequestFailure, read } from "../../lib/query-client";
import { asksSomebody, failedStepOf, goesOnAlone, isBlock, ladderIdOf, heldUp, leftByTheTriage, plexCheckOwed, seasonCode, setAsideCards, standsFor, tabHolding, todoCards, triageWait } from "../../lib/arrival-slots";
import { removalMedium, removalTarget } from "../../lib/staged-removal";
import { currentQueueQuery, currentStagingQuery, heldCardWhere, heldRead, journeyAddress, liveFirst, readableCards, servedCardWhere, type AcquisitionQueue, type Staging } from "../../lib/queue";
import type { Schemas } from "../../lib/contract-schemas";
import type { QueueCard } from "../../lib/engine-queue";
import { DECISIONS_QUERY, type Decisions } from "./decision-queries";
import { identityTarget } from "../../lib/held-identity";
import { downloadChip, downloadSentences, downloadShare } from "../../lib/download-standing";
import { filingCardLine } from "../../lib/filing-progress";
import { withheldSentences } from "../../lib/replacement-withheld";
import { cardStanding, causeSentence, plexCheckSaid, stopSaid } from "./card-markup";
import { requesterName } from "../../lib/co-followers";
import { closureWords } from "./closure-markup";
import { failureInWords, isStop, asksAnother, asksAudio, asksYear, abandonedInPlace, mayKeep, mayLeaveBroken, mayLookAgain, reasonInWords, videoBroken } from "../../lib/reasons";
import { isOpenAct, lineWords, queuedActsQuery, type QueuedAct } from "../../lib/queued-acts";
import { takenInWords } from "../../lib/ratio-cost";
import { unansweredSentence } from "../../lib/follow-outcome";
import { lacksSentences } from "../../lib/lacks";
import { notAskedSaid } from "../../lib/not-asked";
import { wholeSeasonSaid } from "../../lib/whole-season";
import { askAgainBlocks, removedSearchAction, repairAsk } from "./search-again-act";
import { tracksSaid } from "../../lib/real-tracks";
import { JOURNEYS_KEY } from "../../lib/query-keys";


/** One rung of a medium's ladder, as the contract answers it. */
type Stage = Schemas["JourneyStage"];

/** Which pip says a rung's state. The six are the interface's drawing. */
const STAGE_PIP: Record<Stage["state"], string> = {
  done: "success",
  now: "info",
  // THE RUNNING STEP'S COLOUR: only a block is said in red, and pink read as one.
  waiting: "info",
  blocked: "danger",
  aside: "neutral",
  skipped: "neutral",
  pending: "neutral",
};

/** What a line of trace wears, under its rung: a block since lifted, a tracker that did not answer. */
const TRACE_PIP = "waiting";

// Between the tab and the acquisition a landing names, in a dial.
const DIAL_SEPARATOR = ":";

// The rungs whose line says a day alone: the wish is dated by its follow's day.
const DAY_ONLY: ReadonlySet<Stage["rung"]> = new Set(["requested"]);

// The mark of a time nobody recorded — never a reconstructed one.
const NO_TIME = "—";

// A LINE SAYS ITS STATE IN WORDS when no time was recorded for it: « — » read
// the same for done, running and never reached. Only a rung never lived keeps
// the mark. A done rung still owes its time — the acts that pass one write it —
// and the word stands only where nothing recorded it.
const WITHOUT_TIME: Partial<Record<Stage["state"], string>> = {
  done: "surfaces.ladder.doneUntimed",
  now: "surfaces.ladder.nowUntimed",
  waiting: "surfaces.ladder.waitingUntimed",
};

/**
 * What a rung's line says of its time, from the epoch it carries (K4b-G3).
 *
 * A rung passed says when; the one in motion, for how long — relative, from its epoch and now; one
 * not reached, that it is to come; one its journey ended before, that it is not applicable — and one
 * its acquisition never lived, before the rung it stands on, keeps the mark of no time.
 *
 * @param stage The rung or the step.
 * @param lived Whether its acquisition lived it — false for a rung before the one it stands on.
 * @param closed Whether its journey is closed: the rung it stopped on will not come.
 * @returns The words.
 */
function timeWords(stage: Stage, lived: boolean, closed = false): string {
  // A DOWNLOAD UNDER WAY SAYS HOW FAR IT IS, or that it was stopped or removed: « en cours » said none of it.
  if (stage.download != null) return downloadChip(stage.download) ?? downloadShare(stage.download)?.label ?? NO_TIME;
  if (stage.at != null) {
    // A DAY, NEVER AN HOUR, where the line only ever said the day: a follow's « demandé » is dated
    // by the day it was added, and a folder set aside by the day he did it.
    if (DAY_ONLY.has(stage.rung) || stage.state === "aside") return dayOf(stage.at);
    return stage.state === "now"
      ? runningSince(stage.at)
      : stampOf(stage.at);
  }
  // A CLOSED JOURNEY'S STOP — the rung it was on, never reached — will not come either (row 866 (c)).
  if (stage.state === "pending") {
    return !lived ? NO_TIME : i18next.t(closed ? "surfaces.ladder.notApplicable" : "surfaces.ladder.upcoming");
  }
  // A RUNG THE JOURNEY WILL NOT REACH — it closed, or ended, before it — is not applicable, never
  // « à venir » nor a bare mark (row 866 (c)).
  if (stage.state === "skipped") return lived ? i18next.t("surfaces.ladder.notApplicable") : NO_TIME;
  // A STOP IS SAID: « — » beside it read as a stage nothing was known of.
  if (stage.state === "blocked") return i18next.t(asksSomebody(stage) || goesOnAlone(stage)
    ? "surfaces.ladder.waitingUntimed" : "surfaces.ladder.stoppedUntimed");
  const words = WITHOUT_TIME[stage.state];
  return words ? i18next.t(words) : NO_TIME;
}

/**
 * One rung as a line of the sheet — or, for a step of « rangé », a line under it.
 *
 * @param stage The rung or the step.
 * @param name Its name, as the line spells it.
 * @param lived Whether its acquisition lived it; a step always was.
 * @param closed Whether its journey is closed.
 * @returns The line.
 */
function stageLine(stage: Stage, name: string, lived = true, closed = false) {
  return {
    c: name,
    v: timeWords(stage, lived, closed),
    pip: asksSomebody(stage) || goesOnAlone(stage) ? TRACE_PIP : STAGE_PIP[stage.state] ?? "neutral",
    terne: stage.state === "pending" || stage.state === "skipped",
  };
}

/**
 * What stops a journey, in its card's own sentence.
 *
 * @param own The sheet's card, if any.
 * @returns The sentence; undefined for a journey nothing stops, a closed one, and a failed step, whose whole reason
 *     stands above the acts.
 */
function stopOf(own: QueueCard | undefined): string | undefined {
  if (own === undefined || own.closure != null || failedStepOf(own) !== undefined || isStop(own.failedReason)) return undefined;
  const rung = own.ladder?.find((one) => one.state === "blocked" && one.reason !== undefined);
  return rung === undefined ? undefined : stopSaid(own, rung);
}

/**
 * What a request with no journey yet waits on, in its card's own sentence: what its search refused, why its grab or
 * the picked release was not taken, the identifier the trackers refuse. The ladder alone said « cherché » and no more.
 *
 * @param own The sheet's card, if any.
 * @returns The sentence, or undefined for a card that names no such thing.
 */
function requestWaitsOn(own: QueueCard | undefined): string | undefined {
  if (own === undefined || own.journeyId != null || own.closure != null) return undefined;
  const named = own.criteriaUnreadable === true || own.grabFailed != null || own.pickHeld != null || own.trackerKeyRefused === true
    || own.allFiltered === true || own.searchRefusals !== undefined;
  return named ? cardStanding(own).sentence : undefined;
}

/**
 * What a rung is called on the sheet; the Plex check says what it checks, the episode itself or a season's.
 *
 * @param rung The rung.
 * @param own The sheet's card, if any.
 * @returns Its name.
 */
export function stageName(rung: string, own: QueueCard | undefined): string {
  if (rung === "verified" && own?.episode != null) return i18next.t("surfaces.ladder.verifiedEpisode");
  if (rung === "verified" && own?.season != null) return i18next.t("surfaces.ladder.verifiedSeason");
  return i18next.t(`surfaces.ladder.rungs.${rung}`);
}

// The requesters' `via` that say the asking was withdrawn, each with the sheet's line saying what follows.
const REMOVED_LINE: Readonly<Record<string, string>> = {
  followRemoved: "surfaces.card.requester.followRemovedLine",
  requestRemoved: "surfaces.card.requester.requestRemovedLine",
};

/**
 * The sheet's line for a journey whose follow or request was removed, while it still goes on (row 866 (a)).
 *
 * THE DOWNLOAD IS STILL FILED: a completed torrent opens its tunnel whatever its follow
 * (`app/tunnels/arrivals.py` `_torrent_tunnel`). A closed journey says its closure instead, and a download the
 * triage leaves alone (seeding only, or not this instance's) is NOT filed: its sheet says the triage's reason, and
 * « il sera tout de même rangé » would contradict it. A medium ALREADY FILED is promised nothing either.
 *
 * @param own The sheet's card, if any.
 * @param stages The rungs the journey's read answered.
 * @returns The line, or undefined where nobody's asking was removed, the journey is closed, the triage leaves it, or
 *     the medium is in the library.
 */
function removedLine(own: QueueCard | undefined, stages: readonly Stage[]): string | undefined {
  if (own === undefined || own.closure != null || leftByTheTriage(own)) return undefined;
  if ([...stages, ...(own.ladder ?? [])].some((stage) => stage.rung === "shelved" && stage.state === "done")) return undefined;
  const vias = new Set([own.requester?.via, ...(own.requesters ?? []).map((one) => one.via)]);
  const removed = Object.keys(REMOVED_LINE).find((via) => vias.has(via as never));
  return removed === undefined ? undefined : i18next.t(REMOVED_LINE[removed]);
}

/**
 * The key of a block's cause in a few words: a disk's own state where the server names it.
 *
 * @param reason The block's reason.
 * @param diskState What is, or was, wrong with the disk waited on.
 * @returns The catalogue's key.
 */
function shortCauseKey(reason: string, diskState: Stage["diskState"]): string {
  return diskState == null ? `surfaces.ladder.causeShort.${reason}` : `surfaces.ladder.diskShort.${diskState}`;
}

/**
 * What the merged metadata line says when a part of it failed: which one, and why where the part says.
 *
 * @param step The merged line's stage, carrying the first failed part's reason.
 * @param failed The failed parts, in the served order.
 * @returns The words.
 */
function failedWords(step: Stage, failed: Stage["rung"][]): string {
  const names = failed.map((rung) => i18next.t(`surfaces.ladder.parts.${rung}`));
  const parts = names.length === 1 ? names[0] : i18next.t("surfaces.ladder.partsJoin", { first: names[0], second: names[1] });
  return step.reason === undefined
    ? i18next.t("surfaces.ladder.partFailed", { parts })
    : i18next.t("surfaces.ladder.partFailedCause", { parts, cause: i18next.t(shortCauseKey(step.reason, step.diskState)) });
}

/** A decision, pending or settled, as the journey sheet reads it: its folder, title and journey. */
type JourneyDecision = { folder?: string | null; title?: string | null; journeyId?: string | null };

/**
 * The decision whose journey a sheet shows: the one naming that journey, pending first.
 *
 * BY THE JOURNEY'S ID (served-state P2): a medium opened from a decision — its folder, or a shelved
 * medium the Médiathèque names — has no card in the queue or the staging; its decision names the
 * journey its folder's tunnel is (row 101, row 141), and the sheet is addressed by that id.
 *
 * @param decisions The decisions read, both lists.
 * @param ladderId The id the sheet is addressed by.
 * @returns The decision, or undefined where none names that journey.
 */
function decisionOfJourney(decisions: Decisions | undefined, ladderId: string): JourneyDecision | undefined {
  const named = (decision: JourneyDecision) => decision.journeyId === ladderId;
  return (decisions?.pending as JourneyDecision[] | undefined)?.find(named)
    ?? (decisions?.settled as JourneyDecision[] | undefined)?.find(named);
}

/**
 * What « Voir la fiche » carries from a journey: the medium's identity, or nothing.
 *
 * A TITLE IS NOT AN ADDRESS (B-616): two media share one, and a journey's title is the acquisition's, which the
 * library may hold under another. The identity is the journey's own: its card's, else the one its folder has by the
 * decision that names this journey, or that carries its folder. Knowing none, the act is not offered: never a
 * button that leads nowhere, or to another medium (DOIT-7).
 *
 * @param subject The id the sheet is addressed by.
 * @param title The medium, or its folder.
 * @param own The journey's card, when one serves it.
 * @param decisions The decisions read, both lists.
 * @returns The act's target, or null when no identity is known.
 */
function sheetTarget(
  subject: string, title: string, own: QueueCard | undefined, decisions: Decisions | undefined,
): Record<string, string> | null {
  const settled = decisions?.settled.find((one) => one.journeyId === subject);
  // A CHOICE NOT APPLIED IS NOT WHAT ITS FOLDER IS: the sheet is the one of the medium it is still held as.
  const held = settled?.heldAs === undefined ? settled?.choice : settled.heldAs;
  // THE KIND comes with the identity it was read beside — the card's, the decision's — because a film and a show
  // can share one provider number (row 533).
  const carried = [
    identityTarget(own?.ids, own?.kind),
    held == null ? {} : identityTarget({ [held.provider]: String(held.id) }, settled?.kind),
  ].find((one) => Object.keys(one).length > 0);
  return carried === undefined ? null : { mediasheet: title, ...carried };
}

/**
 * Whether the medium's identification is behind it: the rung « identifié » done.
 *
 * @param stages The journey's rungs.
 * @returns True once that rung is done.
 */
function identifiedDone(stages: Stage[]): boolean {
  return stages.some((stage) => stage.rung === "identified" && stage.state === "done");
}

/**
 * Whether the medium is filed: the server identifies it again no more, whatever Plex still has to say.
 *
 * @param stages The journey's stages.
 * @returns True once « rangé » is passed.
 */
function filedDone(stages: Stage[]): boolean {
  return stages.some((stage) => stage.rung === "shelved" && stage.state === "done");
}

/**
 * Whether a card is one a journey sheet's id names: its acquisition's id, or — no acquisition carrying
 * it, a direct add — its tunnel's (`ladderIdOf`, DESIGN § 3.2).
 *
 * @param ladderId The id the sheet is addressed by.
 * @returns The predicate.
 */
function ofLadder(ladderId: string): (card: { journeyId?: string | null; acquisitionId?: string | null }) => boolean {
  return (card) => card.acquisitionId === ladderId || (card.acquisitionId == null && card.journeyId === ladderId);
}

/**
 * The card a journey sheet's id names, among the cards given: the live one first.
 *
 * @param cards The cards served.
 * @param ladderId The id the sheet is addressed by.
 * @returns The card, or undefined where none serves the id.
 */
function ladderCardOf(cards: readonly QueueCard[], ladderId: string): QueueCard | undefined {
  return liveFirst(cards, ofLadder(ladderId));
}

/**
 * The last card each journey opened here had. A JOURNEY THAT ENDS LOSES ITS CARD, and its open panel stood for ever on
 * the step before (« vérification Plex en cours », preprod, 2026-12-31): its rungs are then read by the key that card
 * carried, and its title and release are the ones it had.
 */
const lastCards = new Map<string, QueueCard>();

/** The journey answers that nothing is kept under its key any more. */
const GONE = 404;

/**
 * The rungs of a journey whose card left the queue and the staging.
 *
 * @param ladderId The id the sheet is addressed by.
 * @returns Them; none for a journey no card of this page had, or that is kept no more.
 */
async function rungsAfterItsCard(ladderId: string): Promise<Stage[]> {
  const journeyId = lastCards.get(ladderId)?.journeyId;
  if (journeyId == null) return [];
  try {
    return await read<Stage[]>(journeyAddress(journeyId));
  } catch (failure) {
    if (!isRequestFailure(failure) || failure.status !== GONE) throw failure;
    lastCards.delete(ladderId);
    return [];
  }
}

/**
 * The stages of one journey, as a query definition.
 *
 * CACHED AND ADDRESSED BY THE ID ITS CARD SERVES (served-state P2): its acquisition's, else its tunnel's
 * (`ladderIdOf`, DESIGN § 3.2). The stages are READ by the card's tunnel key (K4b-G1); a card no tunnel
 * carries yet answers its own ladder — the same list the journey would. A medium no card serves is read by
 * the journey its decision names, and draws no rung where none does.
 *
 * @param ladderId The id the sheet is addressed by.
 * @returns The query.
 */
function journeyQuery(ladderId: string): PanelNeed {
  return {
    queryKey: [...JOURNEYS_KEY, ladderId],
    queryFn: async () => {
      const card = await servedCardWhere(ofLadder(ladderId));
      if (card !== undefined) return card.journeyId != null ? read<Stage[]>(journeyAddress(card.journeyId)) : card.ladder ?? [];
      // NO CARD SERVES IT: the journey a decision names by that id (row 101).
      const decision = decisionOfJourney(await heldRead(DECISIONS_QUERY), ladderId);
      return decision === undefined ? rungsAfterItsCard(ladderId) : read<Stage[]>(journeyAddress(ladderId));
    },
    // AN EMPTY ANSWER IS A « NOT YET », never kept: a sheet opened before the queue served its card read no
    // rung, and the cache's « for ever » kept that nothing under a card that had its ladder by the next
    // opening. A ladder holding a rung stands, refreshed by the events that name a journey.
    staleTime: (query) => (Array.isArray(query.state.data) && query.state.data.length > 0 ? Infinity : 0),
  };
}

/**
 * What a whole season's recovery says of one acquisition: what covers it, and
 * what it covers — each from the served pointer, never a label (DECIDED 5).
 *
 * @param ladderId The id the sheet is addressed by.
 * @param queue The queue's answer, when held.
 * @param staging The staging's answer, when held: a staged card's sheet is its own too.
 * @returns Its own card, the tab holding its cover now, and the cards it covers.
 */
function coverOf(ladderId: string, queue: AcquisitionQueue | undefined, staging: Staging | undefined) {
  const cards = readableCards(queue, staging);
  const own = ladderCardOf(cards, ladderId);
  // THE POINTER NAMES THE COVERING ACQUISITION (K4b-G4), not its journey: a season pack still
  // downloading has none yet. The id a landing is dialled to is that acquisition's.
  const cover = own?.absorbedBy ?? undefined;
  const covering = cover === undefined ? undefined : cards.find((card) => card.acquisitionId === cover);
  return {
    own,
    cover,
    coverKey: cover,
    tab: queue && covering !== undefined && cover !== undefined ? tabHolding(queue, cover) : undefined,
    covered: own?.acquisitionId == null ? [] : cards.filter((card) => card.absorbedBy === own.acquisitionId),
  };
}

/**
 * Whether a covered episode's own torrent is already on its way — its ladder
 * past « attrapé » (Q16: « téléchargement déjà en cours »).
 *
 * @param card The covered card.
 * @returns True once it was grabbed.
 */
function alreadyRunning(card: { ladder?: Stage[] }): boolean {
  return (card.ladder ?? []).some((rung) => rung.rung === "grabbed" && rung.state === "done");
}

// The rungs before the torrent is in the staging area: while one runs, the
// download is still going and there is nothing to put back in the queue.
const BEFORE_ARRIVAL: readonly Stage["rung"][] = ["requested", "searched", "grabbed", "downloading"];

/**
 * Whether a journey's download is still under way: a rung before « arrivé »
 * running now.
 *
 * @param stages Its rungs.
 * @returns True while it downloads.
 */
function running(stages: Stage[]): boolean {
  return stages.some((stage) => stage.state === "now" && BEFORE_ARRIVAL.includes(stage.rung));
}

/** The acts that take a staged medium: one that waits is said in place of « Abandonner ». */
const TAKES_THE_MEDIUM: readonly string[] = ["discard_staged", "delete_staged", "enqueue_staged", "reclassify_staged"];

/**
 * Who marked a closure seen, and when: one mark for every account.
 *
 * @param closure The closure, as served.
 * @returns The sentence; without a name where the server gives none.
 */
function closureSeenWords(closure: { seenAt?: number; seenBy?: { name: string; removed?: boolean } }): string {
  const day = stampOf(closure.seenAt ?? 0);
  return closure.seenBy === undefined ? i18next.t("surfaces.card.closure.seen", { day })
    : i18next.t("surfaces.card.closure.seenBy", { day, name: requesterName(closure.seenBy) });
}

/**
 * The act asked by hand that this journey's medium waits for, if any.
 *
 * @param own The sheet's card, if any.
 * @param acts The acts, as last read.
 * @returns The open act.
 */
function openActOn(own: QueueCard | undefined, acts: readonly QueuedAct[] | undefined): QueuedAct | undefined {
  if (own === undefined) return undefined;
  return (acts ?? []).find((act) => isOpenAct(act) && TAKES_THE_MEDIUM.includes(act.verb)
    && (act.journeyId !== null && own.journeyId != null ? act.journeyId === own.journeyId
      : act.mediaId !== null && act.mediaId === own.mediaId));
}

/**
 * « Abandonner » on the journey's staged medium, or « Annuler » on the act that already waits on it.
 *
 * OFFERED WHATEVER THE STEP, a copy and a wait for the disk included: the act waits its turn and is taken back like
 * any other. Not once the medium left the staging: its card then serves no `mediaId`.
 *
 * @param own The sheet's card, if any.
 * @param waiting The act that waits on its medium.
 * @returns The acts.
 */
function mediumActs(own: QueueCard | undefined, waiting: QueuedAct | undefined): Action[] {
  if (waiting !== undefined) {
    return !waiting.cancellable ? [] : [{
      text: i18next.t("acts.cancel"), icone: icons.close, target: { "queued-act-cancel": waiting.uid },
    }];
  }
  if (own !== undefined && own.closure == null && idOffered(own.journeyId) && abandonedInPlace(own))
    return [{
      text: i18next.t("panels.journey.abandon"), icone: icons.trash, ton: "danger",
      target: { "lost-abandon": own.title, [JOURNEY_ID]: carriedId(own.journeyId) },
    }];
  if (own === undefined || removalMedium(own) === null || own.closure != null) return [];
  return [{
    text: i18next.t("panels.journey.abandon"), icone: icons.trash, ton: "danger",
    target: { "journey-abandon": own.title, ...removalTarget(own) },
  }];
}

/**
 * What « À traiter » or « Mis de côté » names a journey's card by, where it stands for others at rest on its folder.
 *
 * @param own The sheet's card.
 * @param queue The queue's answer, when held.
 * @returns Every journey it stands for; undefined for one that stands for itself, or that another's card stands for.
 */
function namedInTodo(own: QueueCard, queue: AcquisitionQueue | undefined): string | undefined {
  if (queue === undefined || own.journeyId == null) return undefined;
  const rights = heldRights();
  const drawn = [...todoCards(queue, (card) => isOwn(card, rights)), ...setAsideCards(queue)].find((card) => card.journeyId === own.journeyId);
  return drawn === undefined ? undefined : standsFor(drawn);
}

/**
 * Builds one journey's descriptor.
 *
 * A JOURNEY PER ACQUISITION (Q14 = A): the subject is the id its card serves — its wanted row's, else
 * its tunnel's (`ladderIdOf`, DESIGN § 3.2) — or the journey a decision names (served-state P2).
 *
 * Args:
 *     subject: The id the sheet is addressed by.
 *     cache: What the query cache holds.
 *
 * Returns:
 *     The descriptor, or null while the stages have not landed, and where no card and no decision serves the id.
 */
function journeyPanel(subject: string, cache: PanelCache): PanelDescriptor | null {
  const stages = cache.held<Stage[]>(journeyQuery(subject).queryKey);
  if (stages === undefined) return null;
  const translate = i18next.t.bind(i18next);
  const decisions = cache.held<Decisions>(DECISIONS_QUERY.queryKey);
  const { own, cover, coverKey, tab, covered } = coverOf(subject, cache.held<AcquisitionQueue>(currentQueueQuery().queryKey),
    cache.held<Staging>(currentStagingQuery().queryKey));
  const decision = own === undefined ? decisionOfJourney(decisions, subject) : undefined;
  // NO CARD AND NO DECISION SERVES THE ID: nothing opens, and the host says so (the auditor's round 2 on
  // torrent-mate#1416, point 2) — never a sheet with an empty title.
  // BUT FOR A JOURNEY THAT ENDED UNDER ITS OPEN PANEL: it goes on to its last rung, under the names its card had.
  if (own !== undefined) lastCards.set(subject, own);
  const ended = own === undefined && decision === undefined && stages.length > 0 ? lastCards.get(subject) : undefined;
  if (own === undefined && decision === undefined && ended?.journeyId == null) return null;
  // THE WORDS ARE THE CARD'S, else its decision's: the id names it, the title only says it.
  const named = own ?? ended;
  const title = named?.title ?? decision?.title ?? decision?.folder ?? "";
  const item = named === undefined ? undefined
    : namedInTodo(named, cache.held<AcquisitionQueue>(currentQueueQuery().queryKey)) ?? seasonCode(named);
  // THE TUNNEL'S VERBS ARE ADDRESSED BY ITS KEY (K4b-G1): a card no tunnel carries yet offers none.
  const tunnelled = own?.journeyId != null;
  // THE YEAR IS ASKED OF WHOEVER MAY SEND IT: a field with no act under it would take what nobody can send.
  // A YEAR TYPED WRONG IS CORRECTED WHERE IT WAS TYPED, as long as the server says it still can be.
  const typedYear = own?.typedYear;
  const yearAsked = tunnelled && (asksYear(own?.failedReason) || typedYear !== undefined)
    && offeredActs([{ target: { "journey-year": title } }], own ?? {}, heldRights()).length > 0;
  // THE MOVE OF A REQUESTER IS ADDRESSED BY THE MEDIUM'S KEY, read off the card's own identity: offered only where it serves one.
  // A REMOVED FOLLOW HAS NOBODY TO BE HANDED FROM: the server finds none under the key.
  const reassignKey = own === undefined || askRemoved(own) ? null : followKeyOf(own);
  const standing = stages.length === 0 ? 0 : currentRung(stages);
  const season = own?.season ?? null;
  // THE RELEASE IS THE CARD'S ALONE, the name its torrent carries (SR4). A decision's `folder` is the staging
  // folder's PATH, renamed to the medium's own name once identified: printed as « release » it showed a server
  // path (row 836, L3). Where the card names none, the journey says « Parcours de l'acquisition » alone.
  const release = named?.release || null;
  const toSheet = sheetTarget(subject, title, named, decisions);
  // COVERED BY A WHOLE SEASON'S RECOVERY (Q6): the pointer, FOLLOWED (§ 13) —
  // the tab holding the season's card now, that card named — or, once the
  // season has left both tabs, where it went and the sheet.
  const pointer: { note: string; action: Action | null } | null = cover === undefined ? null : tab !== undefined
    ? {
        note: translate("panels.journey.absorbedBy", { season }),
        action: {
          text: translate("panels.journey.seeSeasonCard"), icone: icons.eye, ton: "primary" as const,
          target: { go: "acq", dial: `${tab}${DIAL_SEPARATOR}${coverKey}` },
        },
      }
    : {
        note: translate("panels.journey.absorbedEnded", { season }),
        action: toSheet === null ? null : { text: translate("panels.journey.seeSheet"), icone: icons.eye,
          ton: "primary" as const, target: toSheet },
      };
  // A CLOSED JOURNEY RUNS NOTHING AGAIN (a closure that reopens opens a new one): what it did not reach will not come.
  const closed = own?.closure != null;
  const removed = removedLine(own, stages);
  const waiting = openActOn(own, cache.held<{ acts: QueuedAct[] }>(queuedActsQuery.queryKey)?.acts);
  const held = heldUp(own?.ladder === undefined ? { ladder: stages } : own);
  // WHAT ITS CARD SAYS SHORT is said whole here: the trackers by their names, the maintenance that runs before it.
  const waits = own?.closure != null ? undefined : own?.ladder?.find((rung) => rung.reason === "queued"
    || (rung.reason === "tracker_unreachable" && !isBlock(own)));
  const stop = held === null && waits === undefined ? stopOf(own) : undefined;
  // A WAIT ALREADY SAID IS SAID ONCE: the card's own sentence is then the same.
  const why = waits === undefined ? requestWaitsOn(own) : undefined;
  const notAsked = notAskedSaid(own?.kind, own?.askedFor);
  const wholeSeason = wholeSeasonSaid(own);
  const copy = stages.find((stage) => stage.filing != null)?.filing ?? undefined;
  const tracks = tracksSaid(own?.tracksRead, asksAudio(own?.failedReason));
  return {
    address: "ladder:" + subject,
    title: item === undefined ? title : `${title} · ${item}`,
    // THE RELEASE ITS OWN ACQUISITION FOLLOWED: the one its card carries (SR4 —
    // the season's pack for a season, the episode's own for an episode), else
    // the folder of its decision; none named while neither knows, never
    // another journey's.
    meta: release === null ? [translate("panels.journey.metaAlone")]
      : [translate("panels.journey.metaBefore"), { m: release }],
    blocs: [
      // THE FIRST LINE OF A CLOSED JOURNEY IS ITS CLOSURE'S SENTENCE (row 866 (c)): why it ended, what follows.
      ...(own?.closure == null ? [] : [{ type: "note" as const, text: closureWords(own.closure) }]),
      // AND WHO SETTLED IT, FOR EVERYBODY: it left « À traiter » by one person's act, which nobody else has to guess.
      ...(own?.closure?.seenAt === undefined ? [] : [{ type: "note" as const, text: closureSeenWords(own.closure) }]),
      // THE RELEASE NAMED ABOVE IS ANOTHER FILM'S: said before any rung reads as this one's.
      ...(own?.takenInstead === undefined ? [] : [{
        type: "note" as const, text: translate("surfaces.card.takenInstead", { taken: own.takenInstead }),
      }]),
      // A SEASON THE ENGINE ASKED WHOLE: its card's own sentence, with its size.
      ...(wholeSeason === null ? [] : [{ type: "note" as const, text: wholeSeason }]),
      // THE MEDIUM NAMED ABOVE IS NOT THE ONE ASKED FOR: its card's own sentence.
      ...(notAsked === null ? [] : [{ type: "note" as const, text: notAsked }]),
      ...askAgainBlocks(own?.askedFor, own?.askedForIds),
      // WHAT ITS FILES REALLY HOLD, in its card's own sentence.
      ...(tracks === null ? [] : [{ type: "note" as const, text: tracks }]),
      // ITS FOLDER IS NOT ITS ALONE: everything there is named, in the card's own sentence.
      ...(own?.folderHolds === undefined ? [] : [{
        type: "note" as const, text: translate("surfaces.card.folderHolds", { held: own.folderHolds.join(", ") }),
      }]),
      // WHAT ITS SCRAPE COULD NOT PUT IN PLACE: said, and no failure.
      ...lacksSentences(own?.lacks, stages.some((stage) => stage.rung === "shelved" && stage.state === "done"))
        .map((text) => ({ type: "note" as const, text })),
      // WHAT ITS SCRAPE LEFT FOR A PERSON, each in its whole sentence: the files are named here.
      ...(own?.remarks ?? []).map((one) => ({ type: "note" as const, text: reasonInWords(one) })),
      // WHAT THE TRACKER COUNTS FOR IT, in everyday words: « ratio cost, fixed at the take » was not understood.
      // FOR WHO HOLDS THE ADVANCED INFORMATION: the others have no use for it.
      ...(own?.releaseCost === undefined || !heldRights().holds("library.details") ? [] : [{
        type: "note" as const, text: takenInWords(own.releaseCost),
      }]),
      // A REPLACEMENT SAYS SO ON ITS CARD'S PANEL: until the filing the copy in place stays, and from then on it is gone.
      ...(own?.replacing === true ? [{
        type: "note" as const, text: translate(filedDone(stages) ? "panels.journey.replaced" : "panels.journey.replacing"),
      }] : []),
      ...(own?.subtitlesAccepted === true
        ? [{ type: "note" as const, text: translate("panels.follow.subtitlesAccepted") }] : []),
      // A REMOVED FOLLOW OR REQUEST SAYS WHAT HAPPENS NEXT (row 866 (a)): the card keeps the short chip.
      ...(removed === undefined ? [] : [{ type: "note" as const, text: removed }]),
      // A DOWNLOAD COMPLETE THE TRIAGE LEAVES ALONE SAYS WHY, in its card's own sentence: the waiting rung below
      // reads « en attente », and this line says of what.
      ...(own === undefined || triageWait(own) === null ? []
        : [{ type: "note" as const, text: translate(`surfaces.ladder.reasons.${triageWait(own)}`) }]),
      // A JOURNEY HELD UP SAYS BY WHAT, in its card's own sentence: the pipeline's pause, or its folder held.
      // ITS CARD'S LADDER ANSWERS where a card serves it: the journey's own read is kept from before the pause.
      ...(held === null ? [] : [{ type: "note" as const, text: translate(`surfaces.ladder.reasons.${held}`) }]),
      ...(waits === undefined ? [] : [{ type: "note" as const, text: causeSentence(waits) }]),
      // A REQUEST THAT WAITS SAYS WHY, in its card's own sentence.
      ...(why === undefined ? [] : [{ type: "note" as const, text: why }]),
      // A JOURNEY STOPPED SAYS WHY, in its card's own sentence: a failed step says its whole one above the acts.
      ...(stop === undefined ? [] : [{ type: "note" as const, text: stop }]),
      // FILED, AND PLEX IS ASKED: nothing is wrong, and it says so, since when and until when (operator, 2026-12-30:
      // « on peut pas savoir est-ce qu'il y a vraiment un problème »). A check that found something says that instead. // french-ok: operator verbatim
      ...(own === undefined || own.closure != null || own.plexMatch != null || own.failedStep != null || isBlock(own) || !plexCheckOwed(own) ? []
        : [{ type: "note" as const, text: translate("panels.journey.plexFine", { check: plexCheckSaid(own.plexCheck) }) }]),
      ...(pointer === null ? [] : [{ type: "note" as const, text: pointer.note }]),
      // WHAT WAS ASKED OF THIS MEDIUM AND WAITS ITS TURN, in the words the list of acts says it.
      ...(waiting === undefined ? [] : [{ type: "note" as const, text: translate("panels.journey.queuedAct", {
        state: translate(`acts.state.${waiting.state}`), line: lineWords(waiting),
      }) }]),
      // A JOURNEY NO STAGE IS RECORDED FOR SAYS SO: an empty list drew an empty bar under the title, and the
      // note under it spoke of stages « à venir » the sheet did not show (the rehearsal's reading, finding 7).
      stages.length === 0 ? { type: "note" as const, text: translate("panels.journey.noStage") } : {
        type: "faits",
        // THE LADDER WHOLE: its eight rungs, and under « rangé » the four
        // lines of the steps it merges, from the same answer the card reads. A
        // covered episode's stops at the rung it had reached: the season's
        // progress is the season's to say.
        lignes: stages.flatMap((stage, index) => [
          stageLine(stage, stageName(stage.rung, own), index >= standing, closed),
          // WHY A DOWNLOAD DOES NOT MOVE, since when, and what will happen.
          ...(stage.download ? downloadSentences(stage.download, stage.replacementWithheld != null).map((sentence) => ({
            c: sentence, v: "", pip: STAGE_PIP.waiting, terne: false,
          })) : []),
          // A DEAD DOWNLOAD WHOSE REPLACEMENT IS HELD BACK says since when and why — two lines under its rung (row 954).
          ...(stage.replacementWithheld ? withheldSentences(stage.replacementWithheld, stampOf).map((sentence) => ({
            c: sentence, v: "", pip: TRACE_PIP, terne: false,
          })) : []),
          // EACH BLOCK THE ENGINE LIFTED ON THIS RUNG, its trace (Q7,
          // maquette-blocked § 1.4): « bloqué — <cause> » and « repris », timed.
          ...(stage.blocks ?? []).flatMap((block) => [
            { c: block.stopped === true ? translate("surfaces.ladder.stoppedLine")
                : translate("surfaces.ladder.blockedLine", { cause: translate(shortCauseKey(block.reason, block.diskState)) }),
              v: momentOf(block.since), pip: TRACE_PIP, terne: false },
            { c: translate("surfaces.ladder.resumedLine"), v: momentOf(block.resumedAt), pip: STAGE_PIP.now, terne: false },
          ]),
          // A TRACKER THAT DID NOT ANSWER THE SEARCH THAT CHOSE, under the rung of the choice.
          ...[unansweredSentence(stage.unansweredTrackers, translate)].filter((sentence) => sentence !== null).map((sentence) => ({
            c: sentence, v: "", pip: TRACE_PIP, terne: false,
          })),
          // EACH EPISODE A PACK'S FILING LEFT IN PLACE, a later choice holding
          // its file (Q9, maquette-blocked § 1.6): named here, no card drawn.
          ...(stage.keptNewer ?? []).map((episode) => ({
            c: translate("panels.journey.keptNewer", { episode }), v: NO_TIME, pip: STAGE_PIP.done, terne: false,
          })),
          // THE FOUR LINES UNDER « RANGÉ » (operator, 2026-12-23, answer A of row 867): trié par
          // catégorie · métadonnées écrites · bande-annonce récupérée · déplacé sur un disque — the
          // sheet only; the card keeps its eight rungs. The metadata line merges the posters, and
          // a failed part is named in its words (`shelvedSteps`).
          ...shelvedSteps(stage.steps ?? []).map(({ stage: step, failed }) => {
            const line = stageLine(step, translate("surfaces.ladder.step", {
              name: translate(`surfaces.ladder.steps.${step.rung}`),
            }), true, closed);
            if (failed.length > 0) return { ...line, v: failedWords(step, failed) };
            // THE MOVE UNDER WAY NAMES ITS DISK: since when it runs, « rangé » above says it.
            return step.rung === "shelved" && copy !== undefined ? { ...line, v: translate("surfaces.filing.toward", { disk: copy.disk }) } : line;
          }),
        ]),
      },
      // THE DECISION THAT IDENTIFIED IT, once « identifié » is passed (L24 S1):
      // the block says itself nothing when the medium has none.
      identifiedDone(stages) ? {
        type: "decision", subject: title, journeyId: named?.journeyId ?? null, mediaId: named?.mediaId ?? null,
        ids: named?.ids ?? undefined, kind: named?.kind ?? null,
      } : null,
      // A CLOSED JOURNEY HAS NOTHING « à venir »: the note that explains the word would speak of none.
      // THE COPY UNDER WAY TAKES ITS PLACE, in one line: it begins while the sheet is read, and neither a rung nor an act may
      // move under the finger. Its whole sentence and its folder are on its run's page.
      stages.length === 0 || closed ? null
        : { type: "note", text: copy === undefined ? translate("panels.journey.provenanceNote") : filingCardLine(copy) },
      // A CARD STOPPED ON A FAILED STEP SAYS WHY IN FULL, once, above the acts that answer it (row 949): its card says the
      // step and a short cause, the whole sentence with its way out is here — the same words the run page says.
      own === undefined || (failedStepOf(own) === undefined && !isStop(own.failedReason)) ? null
        : { type: "note", text: failureInWords(failedStepOf(own) ?? "", own?.failedReason) },
      // A FILM NO SOURCE DATES IS DATED HERE, above the act that sends the year, for whoever may send it.
      yearAsked ? { type: "filmYear", journeyId: carriedId(own?.journeyId), ...(typedYear === undefined ? {} : { typed: typedYear }) } : null,
      {
        type: "actions",
        // OWN TUNNEL (§ 17): the tunnel's verbs are offered on an acquisition
        // the account asked for, or to one that pilots every acquisition.
        actions: offeredActs<Action | null>(pointer !== null
          // A COVERED EPISODE IS NOT RELAUNCHED ALONE (17:36: « aucun
          // téléchargement … en parallèle »): its journey offers the pointer.
          ? [...(pointer.action === null ? [] : [pointer.action]), ...(tab === undefined || toSheet === null ? [] : [{
              text: translate("panels.journey.seeSheet"), icone: icons.eye, target: toSheet,
            }])]
          : [
          // THE SEASON'S JOURNEY NAMES EACH EPISODE IT COVERS, with its state,
          // each a path to that episode's own journey (Q16 = A).
          ...covered.flatMap((card) => {
            const episodeLadder = ladderIdOf(card);
            return episodeLadder === null ? [] : [{
              text: translate(alreadyRunning(card) ? "panels.journey.absorbedRunning" : "panels.journey.absorbedCovered",
                { episode: seasonCode(card) ?? "" }),
              icone: icons.refresh,
              target: { journey: episodeLadder },
            }];
          }),
          // ITS TORRENT WAS REMOVED: the search it waits for, asked now.
          removedSearchAction(own),
          repairAsk(own),
          // THE TUNNEL'S OWN VERBS (B-302, §20: it « reprend là où il s'est
          // arrêté, par l'opérateur »). Their `data-*` names are answered by
          // `lib/verbs`: a verb that never existed in the engine had no branch
          // to move there. A DOWNLOAD STILL RUNNING has not stopped: nothing is
          // put back in the queue while it goes on.
          // A FILM WHOSE YEAR IS ASKED IS NOT PUT BACK AS IT IS: it would be refused again.
          // NOR A PLEX CHECK, WAITING BETWEEN TWO LOOKS: it is under way, and asked already.
          ...(running(stages) || !tunnelled || closed || own?.plexCheck !== undefined ? [] : asksAudio(own?.failedReason) ? [
            // KEPT AS IT IS, OR SET ASIDE FOR ANOTHER RELEASE: put back as it is, it would ask the same again.
            // THE WHOLE EPISODES OF A PACK FIRST, where nothing else files them without its broken one.
            ...(mayLeaveBroken(own?.failedReason) ? [{ text: translate("panels.journey.audioLeave"), icone: icons.check, ton: "primary" as const,
              target: { "audio-leave": title, [JOURNEY_ID]: carriedId(own?.journeyId) } }] : []),
            // A BROKEN VIDEO NEVER TAKES THE PLACE OF A LIBRARY COPY: kept, the filing would refuse it.
            ...(mayKeep(own?.failedReason) ? [{ text: translate("panels.journey.audioKeep"), icone: icons.check, ...(mayLeaveBroken(own?.failedReason) ? {} : { ton: "primary" as const }),
              target: { "audio-keep": title, [JOURNEY_ID]: carriedId(own?.journeyId) } }] : []),
            // A CLOSED REQUEST SEARCHES NOTHING: the act that could do nothing is not offered.
            ...(mayLookAgain(own?.failedReason) ? [{ text: translate("panels.journey.audioReplace"), icone: icons.search,
              target: { "audio-replace": title, [JOURNEY_ID]: carriedId(own?.journeyId) } }] : []),
            // A BROKEN VIDEO MAY HAVE BEEN PUT RIGHT SINCE: put back, its file is read again.
            ...(videoBroken(own?.failedReason) ? [{ text: translate("panels.journey.requeue"), icone: icons.refresh,
              target: { "journey-requeue": title, [JOURNEY_ID]: carriedId(own?.journeyId) } }] : []),
          ] : asksYear(own?.failedReason) ? [{
            text: translate("panels.journey.yearSend"),
            icone: icons.check,
            ton: "primary" as const,
            target: { "journey-year": title, [JOURNEY_ID]: carriedId(own?.journeyId) },
          }] : [
          // UNDER ITS FIELD: what was typed there is never left behind by a tap on « Remettre en file ».
          ...(typedYear === undefined ? [] : [{
            text: translate("panels.journey.yearCorrect"),
            icone: icons.check,
            target: { "journey-year": title, [JOURNEY_ID]: carriedId(own?.journeyId) },
          }]),
          // A FILM FAR TOO SHORT: another version first, and the relaunch for a file put right since.
          ...(asksAnother(own?.failedReason) ? [{
            text: translate("panels.journey.audioReplace"),
            icone: icons.search,
            ton: "primary" as const,
            target: { "audio-replace": title, [JOURNEY_ID]: carriedId(own?.journeyId) },
          }] : []), {
            text: translate("panels.journey.requeue"),
            icone: icons.refresh,
            ...(asksAnother(own?.failedReason) ? {} : { ton: "primary" as const }),
            target: { "journey-requeue": title, [JOURNEY_ID]: carriedId(own?.journeyId) },
          }]),
          // NOR ON A STOP THAT ASKS ABOUT ITS AUDIO: scraped again, the same files ask the same.
          // NOR ONCE IT IS FILED: the server refuses it, and the act was offered while Plex was waited for.
          ...(tunnelled && !closed && !filedDone(stages) && !asksAudio(own?.failedReason) ? [{
            text: translate("panels.journey.rescrape"),
            icone: icons.search,
            target: { "journey-rescrape": title, [JOURNEY_ID]: carriedId(own?.journeyId) },
          }] : []),
          ...(toSheet === null ? [] : [{
            text: translate("panels.journey.seeSheet"),
            icone: icons.eye,
            target: toSheet,
          }]),
          // « RÉAFFECTER… », to whoever holds the right (round 8 Q13 = A).
          heldRights().holds("acquisition.reassign") && reassignKey !== null && reassignOffered(cache, reassignKey, asMediaKind(own?.kind)) ? reassignAction("card", reassignKey, own?.kind) : null,
          // « ABANDONNER LA DEMANDE », where the person stands (row 1016): a one-off its asker may drop, nothing grabbed.
          requestDropAction(own, title, heldRights().id),
          // « NE PLUS ATTENDRE CET ÉPISODE », where the person stands: a followed show's episode never filed.
          episodeSetAsideAction(own, title),
          // « ABANDONNER » THE MEDIUM ITSELF, copying or waiting for its disk too (product-intent § 6).
          ...mediumActs(own, waiting),
        ], own === undefined ? heldAcquisition(null) : { ...own, ...heldAcquisition(followKeyOf(own), asMediaKind(own.kind)) },
          heldRights()),
      },
    ],
  };
}

registerProducer("ladder", {
  followsEvents: true,
  produce: journeyPanel,
  // THE QUEUE FIRST: it lays the acquisition's ladder where its card stands,
  // and the stages are then read off that one ladder; the decisions name the
  // release when the card carries none.
  needs: (subject) => [currentQueueQuery(), currentStagingQuery(), journeyQuery(subject), DECISIONS_QUERY, accountQuery, queuedActsQuery],
  // HELD WHEN A CARD — queued or staged — OR A DECISION SERVES THE ID: never decoded, never a title
  // (served-state P2). A cold load starts the three reads and waits for them.
  holds: (subject, cache) => {
    const decisions = cache.held<Decisions>(DECISIONS_QUERY.queryKey);
    if (cache.held(currentQueueQuery().queryKey) === undefined || cache.held(currentStagingQuery().queryKey) === undefined
      || decisions === undefined) askFor([currentQueueQuery(), currentStagingQuery(), DECISIONS_QUERY]);
    return heldCardWhere(cache.held, ofLadder(subject)) !== undefined || decisionOfJourney(decisions, subject) !== undefined;
  },
});
