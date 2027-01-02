// Where an arrival sits in Acquisition — by the state of its ladder, never by
// where it came from (ruling 7: the section is a function of the state).
//
// An arrival is an acquisition card (ruling 2). One stopped — for his hand, or
// for an external cause the engine lifts on its own (Q7), or closed and not yet
// seen (Q8, Q9) — is « À traiter »'s; one still on its way is « En vol »'s; one in the library, its
// last rung still to come, has left both — what arrived reads in the
// Médiathèque's « Récents ». One he set aside is « Mis de côté »'s, folded at
// the end of « À traiter » and outside everything it counts (ruling 16).
import type { components } from "../contract/types";
import { type QueueCard } from "./engine-queue.ts";
import { isSetAside } from "./set-aside.ts";

/** The lists an arrival can join; `checking` holds the arrivals filed whose Plex check is still owed. */
export type ArrivalSection = { blocked: QueueCard[]; inFlight: QueueCard[]; setAside: QueueCard[]; checking: QueueCard[] };

// The rung « rangé »: an arrival past it is in the library.
const SHELVED = "shelved";
// The rung « vérifié dans Plex », the last one: until it is done the journey is not over.
const VERIFIED = "verified";
// The states of a rung a journey stands on and is working at: running, or waiting its turn inside it. A rung
// merely `pending` is one nobody is on: a check that has not begun is not a check in progress.
const UNDERWAY_STATES: ReadonlySet<string> = new Set(["now", "waiting"]);

/**
 * Whether a card is filed in the library and its Plex check is still owed.
 *
 * The filing ends a film's follow, and the tunnel then waits on Plex: for that time the card stays on « En
 * cours », said « vérification Plex en cours », so no tab reads empty over a journey still running.
 *
 * ONLY WHILE THE CHECK RUNS. The server lays « vérifié » `now` or `waiting` for a journey standing on its Plex
 * check, and `pending` for one that is not on it (a journey ended with no check): said « vérification Plex en
 * cours », that one would stand on « En cours » for ever, where nothing moves.
 *
 * @param card A card of any list of the queue's answer.
 * @returns True when « rangé » is done and « vérifié dans Plex » is running or waiting its turn.
 */
export function plexCheckOwed(card: { ladder?: readonly { rung: string; state: string }[] | null }): boolean {
  const ladder = card.ladder ?? [];
  return ladder.some((rung) => rung.rung === SHELVED && rung.state === "done")
    && ladder.some((rung) => rung.rung === VERIFIED && UNDERWAY_STATES.has(rung.state));
}

/**
 * Whether a card stands in « À traiter » (Q7): a rung stopped for his hand
 * (`blocked`), a rung the ENGINE classifies as stopped — `resumes` set, an
 * external cause it lifts on its own — or a closure not yet seen. A rung merely
 * queued (a maintenance run, the supervisor's bound) carries no `resumes`: it
 * waits in « En cours ». The engine decides; no token list is read here.
 *
 * @param card A card of any list of the queue's answer.
 * @returns True when the card is a block or an unseen closure.
 */
export function isBlock(card: QueueCard): boolean {
  if (card.closure != null) return true;
  if (waitsOnAnOutage(card)) return false;
  return (card.ladder ?? []).some((rung) => rung.state === "blocked" || rung.resumes != null);
}

/**
 * Whether a card is a request for a film that is not released yet: nothing runs, and no pass searches it before.
 *
 * A person's own search may still find or take a release early: the card then says that, and the server serves no
 * release date beside it.
 *
 * @param card A card of any list of the queue's answer.
 * @returns True while the film is awaited.
 */
export function awaitsRelease(
  card: { releaseDate?: string | null; releaseUndated?: boolean; foundNothing?: boolean },
): boolean {
  return card.releaseDate != null || (card.releaseUndated === true && card.foundNothing !== true);
}

// The cause a tracker's outage holds a card by.
const TRACKER_OUTAGE = "tracker_unreachable";

/**
 * Whether a card waits on a tracker that does not answer (ruling A of
 * 2026-12-10): the outage is ONE card in « À traiter » (`outageCards`), and the
 * media it holds stay in « En cours », the reason on their card — a search it
 * left inconclusive and a tunnel it stopped alike.
 *
 * @param card A card of any list of the queue's answer.
 * @returns True when one of its rungs waits on a tracker's outage.
 */
export function waitsOnAnOutage(card: QueueCard): boolean {
  return (card.ladder ?? []).some((rung) => rung.reason === TRACKER_OUTAGE);
}

// The reasons a complete download is left alone by (the contract's `BlockReason`): the triage's two, and the
// arrival watch's two other refusals (the torrent was taken once already, a later release superseded it).
export const TRIAGE_WAITS: ReadonlySet<string> = new Set(["kept_for_seeding", "not_own", "already_taken", "superseded"]);

/** What the triage reading asks of a card: the states and reasons of its rungs. */
type Laddered = { ladder?: readonly { rung?: string; state: string; reason?: string | null }[] | null };

/**
 * Whether a card's download is complete and will never be taken: « arrivé » waits on the triage, its torrent
 * marked for seeding only or not this instance's. No journey opens on it until a hand lifts the mark; the
 * card is read in « À traiter », and its film's sheet never says « en cours ».
 *
 * @param card A card of any list of the queue's answer.
 * @returns True when a rung of its ladder waits on the triage.
 */
export function leftByTheTriage(card: Laddered): boolean {
  return triageWait(card) !== null;
}

/**
 * Why the triage leaves a card's complete download alone — the reason its waiting rung carries.
 *
 * ONE READING of the wait: the card's foot, its panel, its journey sheet and its film's sheet all say the same
 * reason, in the catalogue's `surfaces.ladder.reasons` and `causeShort` words.
 *
 * @param card A card of any list of the queue's answer.
 * @returns The triage's reason, or null when no rung of the card waits on the triage.
 */
export function triageWait(card: Laddered): string | null {
  const rung = (card.ladder ?? []).find((one) => one.state === "waiting" && TRIAGE_WAITS.has(one.reason ?? ""));
  return rung?.reason ?? null;
}

/** The reason of a Plex check whose answer is somebody's to give. */
const PLEX_ANSWER = "plex_match";

/** The reason of a folder whose identity somebody is asked to choose. */
const IDENTITY_ANSWER = "identity_pending";

/** The step a check that failed in Plex is named by: no pipeline step, so its card serves none. */
const PLEX_STEP = "plex";

/**
 * The step a card stopped on, a Plex check that failed included.
 *
 * @param card The card.
 * @returns The step's key, or undefined for a card no error stopped.
 */
export function failedStepOf(card: Laddered & { failedStep?: string }): string | undefined {
  return card.failedStep ?? ((card.ladder ?? []).some((rung) => rung.rung === "verified" && rung.reason === "step_error") ? PLEX_STEP : undefined);
}

/**
 * Whether a stopped rung goes on by itself once its cause is gone: a disk, a room, a service, a ratio.
 *
 * @param rung The rung.
 * @returns True when nobody has to lift it: it waits, and nothing of the medium is broken.
 */
export function goesOnAlone(rung: { state: string; resumes?: string | null }): boolean {
  return rung.state === "blocked" && rung.resumes === "auto";
}

/**
 * Whether a rung waits for somebody's answer or gesture, rather than for its turn, a disk or a look at Plex.
 *
 * @param rung The rung.
 * @returns True when it asks somebody something.
 */
export function asksSomebody(rung: { state: string; reason?: string | null }): boolean {
  // A PLEX CHECK THAT ASKS IS SERVED AS A STOP, and nothing failed: the folder is filed (operator, 2027-01-01).
  // AND A CHOICE OF IDENTITY the same: it waits for somebody, and nothing is broken.
  return rung.reason === PLEX_ANSWER || rung.reason === IDENTITY_ANSWER ? rung.state === "waiting" || rung.state === "blocked"
    : rung.state === "waiting" && TRIAGE_WAITS.has(rung.reason ?? "");
}

/** What holds a journey that nobody has to lift: it goes on by itself, and its sheet says what it waits for. */
const HELD_UP: ReadonlySet<string> = new Set(["pipeline_paused", "medium_held"]);

/**
 * What holds a card's journey up without a hand to lift it: the pipeline's pause, or its folder taken by another.
 *
 * @param card A card of any list of the queue's answer, or any list of rungs.
 * @returns The reason its waiting rung carries, or null when nothing holds it.
 */
export function heldUp(card: Laddered): string | null {
  const rung = (card.ladder ?? []).find((one) => one.state === "waiting" && HELD_UP.has(one.reason ?? ""));
  return rung?.reason ?? null;
}

/** One torrent whose files left the disk while its seeding was owed (the contract's `LostSeed`). */
export type LostSeed = components["schemas"]["LostSeed"];

/** One show followed that nothing has come of for two years (the contract's `LongWait`). */
export type LongWait = components["schemas"]["LongWait"];

/** One tracker's outage, as the queue serves it (the contract's `TrackerOutage`). */
export type TrackerOutage = components["schemas"]["TrackerOutage"];

/**
 * The outages « À traiter » draws, one card each, whatever the searches they hold.
 *
 * @param queue The queue's answer.
 * @returns Them, in the order the queue answers them.
 */
export function outageCards(queue: { outages?: TrackerOutage[] }): TrackerOutage[] {
  return queue.outages ?? [];
}

/**
 * Sorts the arrivals into the lists that draw them.
 *
 * @param arrivals The arrival cards, each on its ladder.
 * @returns The cards each list gains; a shelved arrival joins neither.
 */
export function slotArrivals(arrivals: QueueCard[]): ArrivalSection {
  const section: ArrivalSection = { blocked: [], inFlight: [], setAside: [], checking: [] };
  for (const card of arrivals) {
    const ladder = card.ladder ?? [];
    if (isSetAside(card)) section.setAside.push(card);
    else if (isBlock(card)) section.blocked.push(card);
    else if (!ladder.some((rung) => rung.rung === SHELVED && rung.state === "done")) section.inFlight.push(card);
    // FILED, AND PLEX HAS NOT AGREED YET: the journey still runs, and « En cours » keeps its card.
    else if (plexCheckOwed(card)) section.checking.push(card);
  }
  return section;
}

/**
 * Every card « À traiter » counts: EVERY block wherever the queue's answer holds
 * it (Q7) — what the queue has stopped, the arrivals stopped on their ladder,
 * and the cards in flight stopped by an external cause — never one he set
 * aside. ONE derivation, read by the tab, its count, the bar's badge and the
 * season pointer's landing (§13); « En cours » reads its complement.
 *
 * ONE CARD PER MEDIUM: an in-flight row whose arrival is drawn already is the
 * arrival's. AND ONE PER STAGED FOLDER: journeys stopped alike on the folder they
 * share name the same staged medium, say the same thing, and one answer is theirs
 * all, so one of them stands for them: the reader's own where he has one there.
 *
 * FOR WHAT IS DRAWN AND COUNTED ALONE. What asks whether a journey, an episode or an
 * acquisition is stopped reads `stoppedCards`, and a panel `answeringStops`: a journey
 * another's card stands for is stopped all the same.
 *
 * @param queue The queue's answer.
 * @param isReaders Whether a card is the reader's own (`isOwn`); every card, by default.
 * @returns The cards, in the order the queue answers them.
 */
export function todoCards(queue: CardLists, isReaders: (card: QueueCard) => boolean = () => true): QueueCard[] {
  return stopsOf(queue, (arrivals) => arrivals.flatMap((card) => {
    if (card.mediaId == null) return [card];
    const shared = arrivals.filter((other) => other.mediaId === card.mediaId);
    return shared[0] === card ? [shared.find(isReaders) ?? card] : [];
  }));
}

/**
 * What the one card a shared folder draws, in « À traiter » as in « Mis de côté », is named by: each journey it stands
 * for, as the server counts them (`folderJourneys`).
 *
 * @param card The card drawn.
 * @returns « S01, S02 », or all the folder holds where a journey's season is not known; undefined for a card that
 *     stands for itself alone.
 */
export function standsFor(card: Pick<QueueCard, "folderJourneys" | "folderHolds">): string | undefined {
  if (card.folderJourneys === undefined) return undefined;
  return journeysNamed(card.folderJourneys) ?? card.folderHolds?.join(", ");
}

/**
 * What stays in a folder once one journey's own files left it.
 *
 * @param cards The cards the queue serves.
 * @param mediaId The staged medium.
 * @param journeyId The journey whose files go; null where the folder goes whole.
 * @returns The other journeys at rest there, « S02 »; undefined where none is, or none can be named.
 */
export function leftInFolder(cards: readonly QueueCard[], mediaId: string, journeyId: string | null): string | undefined {
  const own = cards.find((card) => card.mediaId === mediaId && card.journeyId === journeyId);
  return journeysNamed((own?.folderJourneys ?? []).filter((one) => one.journeyId !== journeyId));
}

/**
 * The seasons or episodes of several journeys, each once, in their order.
 *
 * @param journeys Them.
 * @returns « S01, S02 »; undefined where there is none, or where one of them is of no known season.
 */
function journeysNamed(journeys: readonly Pick<QueueCard, "season" | "episode">[]): string | undefined {
  const codes = journeys.map(seasonCode);
  return codes.length === 0 || codes.includes(undefined) ? undefined : [...new Set(codes)].sort().join(", ");
}

/** The three lists of the queue's answer a stopped card may be in. */
type CardLists = { blocked: QueueCard[]; arrivals: QueueCard[]; inFlight: QueueCard[] };

/**
 * What the queue has stopped, its stopped arrivals taken as asked.
 *
 * @param queue The queue's answer.
 * @param taken Which of the stopped arrivals are kept.
 * @returns The cards, in the order the queue answers them.
 */
function stopsOf(queue: CardLists, taken: (arrivals: QueueCard[]) => QueueCard[]): QueueCard[] {
  const inFlight = queue.inFlight.filter((row) => !isSetAside(row) && isBlock(row)
    && !queue.arrivals.some((arrival) => sameMedium(row, arrival)));
  return [...queue.blocked.filter((card) => !isSetAside(card)), ...taken(slotArrivals(queue.arrivals).blocked), ...inFlight];
}

/**
 * Every journey stopped, one card each: those `todoCards` draws, and those another's card stands for.
 *
 * @param queue The queue's answer.
 * @returns The cards, in the order the queue answers them.
 */
export function stoppedCards(queue: CardLists): QueueCard[] {
  return stopsOf(queue, (arrivals) => arrivals);
}

/**
 * The stopped cards that answer to a panel's subject, one per staged folder.
 *
 * ITS OWN CARD FIRST, FOLDED AFTER: a panel opened on a journey another's card stands for says its own stop and
 * offers its own acts, and one named by the title they share still finds one journey to act on.
 *
 * @param queue The queue's answer.
 * @param isSubjects Whether a card is the subject's own.
 * @returns The cards, in the order the queue answers them.
 */
export function answeringStops(queue: CardLists, isSubjects: (card: QueueCard) => boolean): QueueCard[] {
  const stopped = stoppedCards(queue).filter(isSubjects);
  return todoCards({ ...queue, arrivals: queue.arrivals.filter(isSubjects) }).filter((card) => stopped.includes(card));
}

/**
 * The acquisition of the card « À traiter » draws for one: its own, or the one that stands for the folder they share.
 *
 * @param queue The queue's answer.
 * @param acquisitionId The acquisition a landing names.
 * @param isReaders Whether a card is the reader's own, as the tab draws it.
 * @returns The id the drawn card serves; the one named where no other card stands for it.
 */
export function drawnFor(queue: CardLists, acquisitionId: string, isReaders: (card: QueueCard) => boolean): string {
  const named = stoppedCards(queue).find((card) => card.acquisitionId === acquisitionId);
  if (named?.mediaId == null || todoCards(queue, isReaders).includes(named)) return acquisitionId;
  return todoCards(queue, isReaders).find((card) => card.mediaId === named.mediaId)?.acquisitionId ?? acquisitionId;
}

/**
 * Every card « Mis de côté » holds: what he set aside, from EVERY list
 * `todoCards` reads — the queue's stopped cards, the arrivals, and the cards in
 * flight — so a row set aside lands here and in no other list (m3 of the lot's
 * reading). Read by the folded section alone — it counts for nothing else.
 *
 * ONE CARD PER MEDIUM, as `todoCards` keeps it: an in-flight row whose arrival
 * is drawn already is the arrival's. AND ONE PER STAGED FOLDER, the latest journey's as the server serves it: the
 * tap that sets a shared folder aside sets each of its cards aside before the server answers.
 *
 * @param queue The queue's answer.
 * @returns The cards, in the order the section draws them.
 */
export function setAsideCards(queue: { blocked: QueueCard[]; arrivals: QueueCard[]; inFlight: QueueCard[] }): QueueCard[] {
  const inFlight = queue.inFlight.filter((row) => isSetAside(row)
    && !queue.arrivals.some((arrival) => sameMedium(row, arrival)));
  const arrivals = slotArrivals(queue.arrivals).setAside;
  const latest = arrivals.filter((card) => card.mediaId == null || card === arrivals.filter((one) => one.mediaId === card.mediaId).at(-1));
  return [...queue.blocked.filter(isSetAside), ...latest, ...inFlight];
}

// The episode a card's subtitle opens with, when it names one.
const EPISODE = /S\d+E\d+/;
// How the key spells a season and an episode: « S03 », « E07 ».
const SEASON_MARK = "S";
const EPISODE_MARK = "E";
const DIGITS = 2;
const KEY_SEPARATOR = "|";

/** What an acquisition is named by: its title, and the season or episode it is of. */
export type AcquisitionNamed = Pick<QueueCard, "title" | "season" | "episode">;

/**
 * The key an acquisition is named by — what `absorbedBy` names, what its
 * ladder and its journey are held under.
 *
 * COMPOSED FROM THE SERVED FIELDS, never from the line (DECIDED 5): the title,
 * then the season and the episode the engine's wanted row holds. A card that
 * names no season is named by its title alone, as every acquisition was before.
 *
 * @param card The acquisition.
 * @returns « Silo|S03 », « Silo|S03E07 », or the title.
 */
export function acquisitionKey(card: AcquisitionNamed): string {
  const code = seasonCode(card);
  return code === undefined ? card.title : card.title + KEY_SEPARATOR + code;
}

/**
 * The season or the episode an acquisition is of, as a card's line and its key spell it.
 *
 * @param card The acquisition's served season and episode.
 * @returns « S03 », « S03E07 », or undefined for a card that names no season.
 */
export function seasonCode(card: Pick<QueueCard, "season" | "episode">): string | undefined {
  if (card.season == null) return undefined;
  const pad = (value: number) => String(value).padStart(DIGITS, "0");
  const episode = card.episode == null ? "" : EPISODE_MARK + pad(card.episode);
  return SEASON_MARK + pad(card.season) + episode;
}

/**
 * The id a card's journey sheet is addressed by (`ladder:<id>`, served-state P2, DESIGN § 3.2): its
 * acquisition's, else its tunnel's — a direct add no acquisition carries is read by its tunnel.
 *
 * SERVED, NEVER COMPOSED. Two tunnels of one acquisition (a closed one, the fresh one a medium back
 * opened) share the acquisition: the sheet resolves that id to the live one first (`panel-journey.ts`).
 *
 * @param card The card.
 * @returns The id, or null for a card that serves neither.
 */
export function ladderIdOf(card: Pick<QueueCard, "journeyId" | "acquisitionId">): string | null {
  return card.acquisitionId ?? card.journeyId ?? null;
}

/**
 * Whether two cards name the same medium: one provider identifier shared, and
 * the same season and episode.
 *
 * BY PROVIDER IDENTITY, NEVER BY TITLE ALONE, and a seed spells one identifier
 * as a number and another as a string. The episode keeps two episodes of one
 * series apart: two torrents, two cards. Where both cards carry the served
 * season, the fields decide; the line is read only where a card carries none.
 *
 * @param one A card.
 * @param other Another card.
 * @returns True when both are the same medium.
 */
function sameMedium(one: QueueCard, other: QueueCard): boolean {
  const own = one.ids as Record<string, unknown> | null;
  const identifiers = other.ids as Record<string, unknown> | null;
  if (own == null || identifiers == null) return false;
  const shared = Object.entries(own).some(([provider, value]) => value != null
    && identifiers[provider] != null && String(identifiers[provider]) === String(value));
  if (one.season != null && other.season != null)
    return shared && one.season === other.season && (one.episode ?? null) === (other.episode ?? null);
  const episode = (card: QueueCard) => card.secondaryLine?.match(EPISODE)?.[0] ?? "";
  return shared && episode(one) === episode(other);
}

/**
 * Every card on its way, before anything is absorbed: what the queue has in
 * flight, and the arrivals on their way — one card per medium.
 *
 * ONE CARD PER MEDIUM. The queue's in-flight row and the arrival of the same
 * torrent are two answers about one medium; drawn both, the tab counts one
 * torrent twice. The arrival stands for both — it carries the ladder and who
 * asked — at the place the queue's row held.
 *
 * @param queue The queue's answer.
 * @returns The cards, in the order the tab draws them.
 */
function onTheirWay(queue: { inFlight: QueueCard[]; arrivals: QueueCard[] }): QueueCard[] {
  const slots = slotArrivals(queue.arrivals);
  const arrivals = [...slots.inFlight, ...slots.checking];
  const drawn = queue.inFlight.map((row) => arrivals.find((arrival) => sameMedium(row, arrival)) ?? row);
  return [...drawn, ...arrivals.filter((arrival) => !drawn.includes(arrival))];
}

/**
 * Every card « En cours » holds — « En vol » alone: the cards on their way,
 * less every one a whole season's recovery COVERS and every block (Q7). ONE derivation, read by the
 * tab, its count and every surface that asks what is on its way (§13).
 *
 * THE ABSORPTION READS THE SERVED POINTER (DECIDED 5): a card whose
 * `absorbedBy` names the acquisition covering it is not drawn; the season's
 * card covers it (Q6), and once that recovery has ended its episodes are not
 * revived by the interface — the engine re-enqueues what it is still short of
 * as ORDINARY cards, which carry no pointer. No label is compared.
 *
 * @param queue The queue's answer.
 * @returns The cards, in the order the tab draws them.
 */
export function inFlightCards(queue: { inFlight: QueueCard[]; arrivals: QueueCard[] }): QueueCard[] {
  // A BLOCK IS NOT ON ITS WAY (Q7): « À traiter » draws it, whichever list holds
  // it — nor is a card set aside: « Mis de côté » draws it (m3).
  return onTheirWay(queue).filter((card) => card.absorbedBy == null && !isBlock(card) && !isSetAside(card));
}

/**
 * The tab of Acquisition that holds a live acquisition's card NOW — « En
 * cours » while on its way, « À traiter » while stopped (Q7) — or
 * nothing once it has left both.
 *
 * @param queue The queue's answer.
 * @param acquisitionId The acquisition's id, as its card serves it.
 * @returns `now`, `todo`, or undefined.
 */
export function tabHolding(
  queue: { inFlight: QueueCard[]; arrivals: QueueCard[]; blocked: QueueCard[] }, acquisitionId: string,
): "now" | "todo" | undefined {
  if (inFlightCards(queue).some((card) => card.acquisitionId === acquisitionId)) return "now";
  return stoppedCards(queue).some((card) => card.acquisitionId === acquisitionId) ? "todo" : undefined;
}

/**
 * Every acquisition still live — « En cours »'s cards and « À traiter »'s: what
 * the season's row reads to say « Demandée » until the library (Q5). ONE
 * derivation with « En cours » (§13): a card shelved has left both.
 *
 * @param queue The queue's answer.
 * @returns The cards.
 */
export function liveCards(queue: { inFlight: QueueCard[]; arrivals: QueueCard[]; blocked: QueueCard[] }): QueueCard[] {
  // A FILM FILED, ITS PLEX CHECK OWED, IS NO LIVE ACQUISITION: the library holds it already. AN EPISODE OR A SEASON
  // STILL IS ONE: the library may not have counted it yet, and its show is what is held (`season-standing.ts`).
  return [...inFlightCards(queue).filter((card) => !plexCheckOwed(card) || card.season != null), ...stoppedCards(queue)];
}

/**
 * The lost seeds « À traiter » draws, one card each: the files gone, the torrent still in the client.
 *
 * @param queue The queue's answer.
 * @returns The lost seeds it serves, none when it serves none.
 */
export function lostSeedCards(queue: { lostSeeds?: LostSeed[] }): LostSeed[] {
  return queue.lostSeeds ?? [];
}

/**
 * The shows « À traiter » proposes to leave, one card each: nothing aired for two years, nothing announced.
 *
 * @param queue The queue's answer.
 * @returns The shows it serves, none when it serves none.
 */
export function longWaitCards(queue: { longWaits?: LongWait[] }): LongWait[] {
  return queue.longWaits ?? [];
}

/** The lists of the queue's answer a journey under way may be in; an answer read short of one serves none there. */
type JourneyLists = CardLists & { takeable?: QueueCard[] };

/**
 * Every journey under way of one medium, one card each, a season after the other.
 *
 * A SHOW HAS ONE JOURNEY PER SEASON, and one per episode asked alone: read as « the first found », a show of five
 * seasons downloading opened the first one's alone (operator, 2026-12-30).
 *
 * THOSE « EN COURS » AND « À TRAITER » DRAW, a stopped one and a Plex check included, and those waiting to be taken,
 * which have a journey of their own. An episode its season's recovery covers is that season's, never a line beside it.
 * ONE PER JOURNEY SHEET: a closed tunnel and the live one of one acquisition open the same sheet, the live one's.
 *
 * @param queue The queue's answer.
 * @param isMediums Whether a card is of the medium.
 * @returns The cards, by season then episode, a whole season before its episodes and an unnumbered card last.
 */
export function journeysUnderWay(queue: JourneyLists, isMediums: (card: QueueCard) => boolean): QueueCard[] {
  const cards = [...inFlightCards(queue), ...stoppedCards(queue),
    ...(queue.takeable ?? []).filter((card) => !isSetAside(card) && !isBlock(card))]
    .filter((card) => isMediums(card) && card.absorbedBy == null);
  const sheets = new Map<string, QueueCard>();
  for (const card of cards) {
    const id = ladderIdOf(card);
    if (id === null) continue;
    const held = sheets.get(id);
    if (held === undefined || (held.closure != null && card.closure == null)) sheets.set(id, card);
  }
  const place = (value: number | null | undefined, absent: number) => value ?? absent;
  return [...sheets.values()].sort((one, other) =>
    place(one.season, Infinity) === place(other.season, Infinity)
      ? place(one.episode, -1) - place(other.episode, -1)
      : place(one.season, Infinity) - place(other.season, Infinity));
}
