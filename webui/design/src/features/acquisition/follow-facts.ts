// WHAT IS TRUE ABOUT ONE MEDIUM, gathered once.
//
// The follow panel's every action is derived from these facts and nothing else
// — never from the screen the panel was opened from. That is what makes the
// panel THE SAME OBJECT everywhere, instead of a family of look-alikes, and it
// is the sentence the engine's producer carried at the top of its own body.
//
// SPLIT OUT OF THE PRODUCER on a SUBJECT rather than on a line count
// — the answer this repository has now taken three times, and it is written
// down in `scripts/frontend_size_ledger.py`'s own reason for existing: a file is
// split on a SUBJECT, never on a line count. What is true about a medium is one
// question, and what the panel OFFERS about it is another.
//
// READ FROM THE SAME DERIVATIONS the urgency sections read. A section that
// computes what is to be grabbed while the panel computes it separately is two
// answers to one question, and they part company on the first change (§13).
import { ofTheSameMedium } from "../../lib/same-medium";
import { identityTarget, providerAddress } from "../../lib/held-identity";
import { mediaRefOf, membershipByRefQuery, unidentifiedMembershipQuery, type Membership } from "../../lib/membership";
import { knownCatalogue, mediaSheetQuery, type CatalogueSeason, type KnownCatalogue } from "../../lib/media-sheet";
import { apartOf, completenessHeld, completenessQuery, heldOverTotal, seasonTally, seasonsQuery, seasonsHeld, type FollowCompleteness, type SeasonsAnswer } from "../../lib/season-rows";
import { removalMedium } from "../../lib/staged-removal";
import { seasonStanding } from "../../lib/season-standing";
import { currentStagingQuery, everyCard, queueKey, queueNow, type AcquisitionQueue, type Staging } from "../../lib/queue";
import { store } from "../../lib/store-access";
import { currentRung } from "../../lib/current-rung";
import { rungStanding } from "../../lib/download-standing";
import i18next from "i18next";
import type { PanelCache } from "../../ui/panel/contract";
import type { QueueCard } from "../../lib/engine-queue";
import { followsQuery, incompleteShowsQuery } from "./queries";
import { withStops } from "./follow-stop";

// THE FEATURE'S OWN RECORD, not a looser copy of it. A slice declared here
// would be a second shape of one thing, and the vocabulary the panel hands on —
// `followStatusLabel`, `STATUS_TONE`, the seasons block — is typed against the real one. The
// fallback below therefore fills every required field rather than leaving them
// undefined, which is what the engine's object literal did in practice.
import type { Follow, FollowSubject } from "./types";
import { awaitedReleaseLabel, followFraction, UNKNOWN_FRACTION } from "./follow-vocabulary";
import { followKeyOf, isOfMedium } from "../../lib/follow-key";
import { costDoor, costDoorBesideProfile, nothingToTakeWord, waitsForAPick, liftedByProfile } from "../../lib/follow-outcome";
import { failureInWords, asksAnother, asksAudio, asksYear, abandonedInPlace, tooShort } from "../../lib/reasons";
import {
  heldUp, inFlightCards, ladderIdOf, leftByTheTriage, liveCards, setAsideCards, answeringStops, triageWait, asksSomebody, failedStepOf, goesOnAlone,
} from "../../lib/arrival-slots";
import { keyRefusedOnly, originLine, plexChip, plexFoundNothing, plexNoSection, plexTitleSuspect } from "./card-markup";
import { followOffered } from "./follow-offer";
import { askedOnce } from "./request-drop";
import { causeOf, opensProfile } from "./todo-order";
import { journeyItem, journeysOf, type JourneysHeld } from "./journeys";
import { DECISIONS_QUERY, type Decisions } from "./decision-queries";
import { settledDecisionOf } from "./decision-block";

// The contract's tokens for a season asked once, in the application: standing, or its request removed (row 627).
const ASKED_ONCE = new Set(["request", "requestRemoved"]);

/** A row of « Incomplets », as far as the panel reads it. */
type IncompleteRow = {
  title: string; owned: number; aired: number; ids?: Record<string, string | number> | null; kind?: string | null;
  /** Of those it lacks, how many something brings. */
  onItsWay?: number;
};

export type { Follow };

/** What is true about the medium a follow panel is about. */
export type FollowFacts = {
  /** The one card the panel stands for, and the list that draws it: its acts lead (`card-acts.ts`). */
  drawn?: { card: QueueCard; list: "todo" | "now" | "aside" };
  follow: FollowSubject;
  /** Number, episodes aired (null when the answer gives no count), episodes held. */
  seasons: [number, number | null, number][];
  /**
   * How many held episodes the fraction does not count — past the catalogue, or with no air date (row 754): said
   * apart in a note, never added to the fraction's numerator.
   */
  apart: number;
  /** The medium has an identity and its seasons read has not landed yet. */
  seasonsPending: boolean;
  /**
   * What the medium's SHEET says its catalogue holds, when the cache holds that sheet: the one source the media
   * screen's « Catalogue connu » line reads (row 786). Null where no sheet is held or it lists no season.
   */
  catalogue: KnownCatalogue | null;
  isFilm: boolean;
  /**
   * Something says where the medium stands: a follow, its card, or the library holding it whole. False for a medium
   * nothing served says anything of, whose panel then draws no state.
   */
  statusKnown: boolean;
  /**
   * Something says what the medium is: a follow, its card or the library. False for a release nothing
   * identifies and no card types (`isFilm` is then only the fall-back that draws it no seasons): the
   * panel says neither « Film » nor « Série » of it.
   */
  kindKnown: boolean;
  /** In the library and missing episodes. */
  incomplete: boolean;
  /** Watched: something is looking for it. */
  isFollowed: boolean;
  /** A season asked once stands for it, no follow: it has a follow's quality page. */
  askedOnce?: boolean;
  inLibrary: boolean;
  /**
   * The rung a medium nobody follows stands on while its acquisition is in
   * flight — what its chip says — « clos » for a closed tunnel not yet seen,
   * or null.
   */
  stage: string | null;
  /** Whether that rung stopped: its chip then wears the tone its card's does, never that of a step which runs. */
  stageStopped?: boolean;
  /**
   * Why the triage leaves its complete download alone (`kept_for_seeding`, `not_own`), or null: the panel says the
   * card's own sentence of it and offers no identification.
   */
  triageWait: string | null;
  /** What holds its journey up by itself (`pipeline_paused`, `medium_held`), or null: the panel says its card's sentence. */
  heldUp: string | null;
  /** Waiting to be taken. */
  toTake: boolean;
  /** Waiting for the operator to resolve it. */
  toResolve: boolean;
  /** Blocked with no staged folder behind it: the door is the quality profile, never the identification (row 615). */
  toProfile: boolean;
  /** Whether the profile can lift any of what the last search refused: false, its door is offered nowhere. */
  profileHelps?: boolean;
  /** Whether every tracker refused the identifier: its way out is Trackers. */
  keyRefused?: boolean;
  /** Whether a card of it waits with criteria nothing can read: asking again is its way out. */
  criteriaUnreadable?: boolean;
  /**
   * A cost limit of the configuration refused every release of its last search: the setting that lifts it, with the
   * door's words. The quality profile lifts none of it. Null otherwise.
   */
  costDoor?: { label: string; setting: string } | null;
  /** A cost limit refused some of them and the profile the others: the limit's door, offered beside the profile's. */
  costDoorBeside?: { label: string; setting: string } | null;
  /** A search kept releases for a person's pick alone (`waitsForAPick`): the picker is the way out. */
  toPick?: boolean;
  /** In « À traiter », a Plex match to confirm or correct. */
  plexMatch: boolean;
  /** Plex holds the right identifier under another title: the match is confirmed, never corrected. */
  plexTitleSuspect: boolean;
  /** And Plex shows no item for the folder: nothing to confirm, corrected or checked again. */
  plexNotFound: boolean;
  /** Because no section of Plex covers it: checked again once one does, never corrected. */
  plexNoSection?: boolean;
  /**
   * In « À traiter », a step that cannot finish: relaunched or abandoned, never resolved. Read over
   * EVERY card there answering to the subject, never the first one: their order says nothing.
   */
  tunnelError: boolean;
  /** One of them waits on its film's year: the act opens the journey it is typed in. */
  asksYear: boolean;
  /** One of them waits on a choice about its audio: the act opens the journey it is made in. */
  asksAudio: boolean;
  /** One of them is a film far too short, in place of which another version can be looked for. */
  asksAnother?: boolean;
  /** One of them is a file too short its request still holds: no release can be picked for it. */
  holdsTooShort?: boolean;
  /** One of them lost its folder, or carries no medium: its journey is given up, nothing is set aside. */
  abandonedInPlace: boolean;
  /** One of them carries a year typed for its film, which can still be corrected in its journey. */
  typedYear: boolean;
  /**
   * What each failed step says in full (row 949): the reason's whole sentence with its way out, else the step's own
   * sentence. Read over EVERY card answering to the subject, never the first one: two folders of one subject refused for
   * two causes say two sentences, and two refused for the same cause say it once (one entry per DISTINCT sentence, in
   * the cards' order). Empty where no card answering to the subject stopped on a step. The panels the card opens say
   * them above their acts — the card says the step and a short cause.
   */
  failures: string[];
  /**
   * The staged medium of each card the panel acts on (row 106) — the card in error « Abandonner »
   * quarantines, the card set aside « Supprimer » deletes, the card « Résoudre » continues: the
   * card's own `mediaId`, carried by the act, never re-found by title at the tap. Null where the
   * card serves none, and where the cards answering to the subject do not serve one single id
   * (`oneMediumOf`).
   */
  errorMedium: string | null;
  setAsideMedium: string | null;
  /** The journey of the card set aside, whose own files « Supprimer » takes while others use the folder. */
  setAsideJourneyId?: string | null;
  resolveMedium: string | null;
  /** The journey of the card to resolve: what names a filed medium in correction, which has no staged one. */
  resolveJourney: string | null;
  /** A closed tunnel the panel stands for (Q8, Q9): its card's title, for the words said of it, else null. */
  closure: string | null;
  /** Somebody marked it seen, for everybody: a notification's link still opens it, and it asks nothing more. */
  closureSeen?: boolean;
  /**
   * The ids the panel's acts address by (served-state P1): the journey's key of the card a tunnel's act
   * (Plex, relaunch) acts on, the closed tunnel's own, the follow's key, and the acquisition id of the
   * card « Récupérer maintenant » takes. Each is the id the cards answering to the subject serve — null
   * where none is served, or where they serve several (two cards of one title): the act is then not
   * offered, never found by the title.
   */
  journeyId: string | null;
  closureJourneyId: string | null;
  followKey: string | null;
  takeAcquisitionId: string | null;
  /** In the folded « Mis de côté »: kept on the disk until he deletes it or handles it. */
  setAside: boolean;
  /** It has a media sheet — an unidentified release has none. */
  hasSheet: boolean;
  /** The identity « Voir la fiche » and « Re-scraper » carry (`identityTarget`): empty where it has no sheet. */
  sheetTarget: Record<string, string>;
  /** An arrived series nobody follows: « Suivre » is proposed (ruling 1), with its identity. */
  followOffer: Record<string, unknown> | null;
  /** Nobody of this account's follows, holds nor asked for it: a title of a list of the catalogue. Its identity, or null. */
  absent: Record<string, unknown> | null;
  /** Episodes held over episodes aired, or null for a film. */
  fraction: string | null;
  /** Where its acquisition came from, whole — the line its card may truncate. */
  origin: string | null;
  /**
   * The id of the journey sheet « Voir le parcours » opens (Q14 = A, served-state P2): the running
   * recovery of a whole season if there is one, else its acquisition — each read off the card
   * (`ladderIdOf`) — or null where no card serves one: the act is then not offered.
   */
  journey: string | null;
  /** Every journey under way of the medium, and what addresses their list: several are listed, never the first alone. */
  journeys?: JourneysHeld;
  /** With several journeys under way, the one the acts of « À traiter » act on, said on each of them: « Saison 3 ». */
  stopItem?: string | null;
  /** The same for the one closed and not yet seen. */
  closureItem?: string | null;
  /** The same for the one release waiting to be taken, the one card to resolve and the one set aside. */
  takeItem?: string | null;
  resolveItem?: string | null;
  setAsideItem?: string | null;
  /** The journey of the one card that asks for a year or a choice about its audio; null where several ask. */
  askingJourney?: string | null;
  /** Every journey the panel stands for is closed: nothing of it runs. */
  ended?: boolean;
  /** The card of « À traiter » or « En cours » the panel stands for, if any: a one-off's drop reads it (row 1016). */
  acquisitionCard: QueueCard | undefined;
};

/**
 * What a panel is about, resolved from its address against the served data (served-state P2).
 *
 * A follow's panel (`follow:<followKey>`) names the served follow; a card's (`journey:`,
 * `acquisition:`, `dossier:`) names the one card its id serves. A medium named by its title alone
 * (`media:<title>`, a card that serves no identity at all) is its words: no card, follow nor act is its own.
 */
export type MediumTarget = {
  /** The medium's title, as its follow or its card serves it: the panel's words. */
  title: string;
  /** The cards the panel's acts and card facts read: the addressed card alone, or every card of the follow. */
  own: (card: QueueCard) => boolean;
  /** The served follow, null where the card's medium is followed by none; absent to look it up by identity. */
  follow?: Follow | null;
  /** The card the address names, when it names one. */
  card?: QueueCard;
  /** The medium's own identity, where the address names it by its ids (`medium-address.ts`). */
  identity?: { ids: Record<string, string | number> | null; kind: string; poster?: string | null };
  /** The list it was opened from could not say whether the library holds it. */
  possessionUnknown?: boolean;
  /**
   * A library folder nothing opens a sheet for (`dossier:`, `folderSubject`), with what its own listing row
   * serves: the panel withholds every act addressed by the title alone, and says only what that row says.
   */
  libraryFolder?: LibraryFolderRow;
};

/** What a library folder's own listing row serves, the one source of its panel's words (row 704). */
export type LibraryFolderRow = {
  /** The row's kind: `movie`, `show`, or null where nothing says it. */
  kind: string | null;
  /** The row's year, null where none is served. */
  year: number | null;
};

/**
 * The target a title names (`media:<title>`): the title, and nothing else. Nothing identifies it, and two media may
 * share it: no card, follow nor identity is read for it, and no act is offered on it.
 *
 * @param title The medium's title.
 * @returns The target.
 */
export function titleTarget(title: string): MediumTarget {
  return { title, own: () => false };
}

/**
 * The staging's answer, once read whole.
 *
 * @param staging What the cache holds under the staging's key.
 * @returns The answer, or undefined while it is not read in its three lists.
 */
function stagingHeld(staging: Staging | undefined): Staging | undefined {
  // NOT YET READ — or read short of its lists — serves no card.
  return staging !== undefined && Array.isArray(staging.stuck) && Array.isArray(staging.moving)
    && Array.isArray(staging.settled) ? staging : undefined;
}

/**
 * The journey a medium's decision names, for a medium no card serves (row 101, row 141).
 *
 * A MEDIUM OPENED FROM A DECISION — its folder, or a shelved medium the Médiathèque names — has no
 * card in the queue or the staging, and so no id of a card. Its decision names the journey its
 * folder's tunnel is: the one waiting on that folder, else its latest settled decision. Read by the
 * folder the panel is named by, a path being an identity where a title is none.
 *
 * @param decisions The decisions read, both lists.
 * @param folder The folder the panel is named by.
 * @returns The journey's id, or null where no decision names one.
 */
function decisionJourneyOf(decisions: Decisions | undefined, folder: string): string | null {
  // NOT YET READ — or read short of its two lists — names no journey.
  if (!Array.isArray(decisions?.pending) || !Array.isArray(decisions?.settled)) return null;
  const pending = decisions.pending.find((decision) => decision.folder === folder);
  return (pending ?? settledDecisionOf(decisions, { title: folder, folder }))?.journeyId ?? null;
}

/**
 * What every answering card stopped on a failed step says in full, for the panel its body opens.
 *
 * Args:
 *     answer: The queue as it answered, if it has.
 *     subject: What the panel is about.
 *     several: Whether several journeys are under way: each sentence then names its own.
 *
 * Returns:
 *     Each distinct sentence (the reason's whole one, else the step's own), in the cards' order; empty where no
 *     answering card stopped on a step.
 */
function failuresOf(answer: AcquisitionQueue | undefined, subject: MediumTarget, several: boolean): string[] {
  const said = (answer ? answeringStops(answer, subject.own) : []).flatMap((one) => {
    const step = failedStepOf(one);
    if (step === undefined) return [];
    const failure = failureInWords(step, one.failedReason);
    return [several ? i18next.t("panels.follow.ofItem", { item: journeyItem(one), said: failure }) : failure];
  });
  return [...new Set(said)];
}

/**
 * The cards a panel's target names, among one section's.
 *
 * Args:
 *     cards: The cards of one section the act reads.
 *     target: What the panel is about.
 *
 * Returns:
 *     The answering cards, none when no card answers to the target.
 */
function answeringCards(cards: readonly QueueCard[], target: MediumTarget): readonly QueueCard[] {
  return cards.filter(target.own);
}

/**
 * The one staged medium the cards answering to a panel's subject serve (row 106).
 *
 * A panel is addressed by a title — or, from a closed card, by its acquisition's key — and two
 * cards of one title (two episodes of a series) name two folders: the first one's id would let
 * « Abandonner » or « Supprimer » move or destroy a folder the operator did not tap. The cards its
 * key names answer first, else every card of its title; they must all serve the same id, as
 * `heldMediaIdOf` asks of a door opened from no card. A null carried makes the verb refuse.
 *
 * Args:
 *     cards: The cards of one section the act reads.
 *     subject: What the panel is about.
 *
 * Returns:
 *     Their one `mediaId`, or null when none or several are served.
 */
function oneMediumOf(cards: readonly QueueCard[], subject: MediumTarget): string | null {
  const served = new Set(answeringCards(cards, subject).map((one) => one.mediaId ?? null));
  const [only] = served;
  return served.size === 1 ? only ?? null : null;
}

/**
 * The one staged medium a removal opened from a panel names: none where several journeys answer, each card its own.
 *
 * @param cards The cards of one section the act reads.
 * @param subject What the panel is about.
 * @returns The folder; null when none, several, or several journeys of one folder answer.
 */
function oneRemovalOf(cards: readonly QueueCard[], subject: MediumTarget): string | null {
  const served = new Map(answeringCards(cards, subject)
    .map((one) => [`${removalMedium(one) ?? ""}|${one.journeyId ?? ""}`, removalMedium(one)]));
  const [only] = served.values();
  return served.size === 1 ? only ?? null : null;
}

/**
 * The one id a field of the cards answering to a panel's subject serves.
 *
 * @param cards The cards of one section the act reads.
 * @param subject What the panel is about.
 * @param field Which id.
 * @returns The id every answering card serves; null when none answers, none serves one, or they differ.
 */
function oneIdOf(cards: readonly QueueCard[], subject: MediumTarget, field: "journeyId" | "acquisitionId"): string | null {
  const served = new Set(answeringCards(cards, subject).map((one) => one[field] ?? null));
  const [only] = served;
  return served.size === 1 ? only ?? null : null;
}

/**
 * The one medium key the cards answering to a panel's subject serve.
 *
 * @param cards The cards of one section the act reads.
 * @param subject What the panel is about.
 * @returns Their `<provider>:<providerId>`; null when none answers, none names a provider, or they differ.
 */
function oneKeyOf(cards: readonly QueueCard[], subject: MediumTarget): string | null {
  const served = new Set(answeringCards(cards, subject).map((one) => followKeyOf(one)));
  const [only] = served;
  return served.size === 1 ? only ?? null : null;
}

/**
 * The provider identity a panel's medium is read by: its card's own where the address names a card,
 * else nothing: a title alone has no identity.
 *
 * Args:
 *     target: What the panel is about.
 *
 * Returns:
 *     The identifiers and the kind, or null where none is known.
 */
export function identityOf(target: MediumTarget): { ids?: Record<string, string | number> | null; kind?: string | null; poster?: string | null } | null {
  // A LIBRARY FOLDER HAS NO IDENTITY: its title names no other item's.
  if (target.libraryFolder !== undefined) return null;
  if (target.card !== undefined) return target.card.ids == null ? null : target.card;
  if (target.identity !== undefined) return target.identity.ids === null ? null : target.identity;
  if (target.follow != null) return target.follow.ids == null ? null : target.follow;
  return null;
}

/**
 * The membership read of a panel's medium: by its provider identity wherever the target serves one.
 *
 * A bare title alone is not asked: nothing says which medium it is.
 * THE ADDRESS'S OWN IDENTITY BEFORE ITS FOLLOW'S: the panel's needs asked the membership under the address, and the
 * follow may put another provider first.
 *
 * Args:
 *     target: What the panel is about.
 *
 * Returns:
 *     The query, its key the same for the panel's need and for its producer.
 */
export function membershipOf(target: MediumTarget): ReturnType<typeof unidentifiedMembershipQuery> | ReturnType<typeof membershipByRefQuery> {
  const medium = target.card ?? target.identity ?? target.follow;
  const ref = medium == null ? null : mediaRefOf(medium.ids, medium.kind);
  return ref === null ? unidentifiedMembershipQuery() : membershipByRefQuery(ref);
}

/**
 * The follow a panel is about: the one its address names, else the follow of its medium's identity.
 *
 * Args:
 *     target: What the panel is about.
 *     followed: The follows held.
 *
 * Returns:
 *     The follow, or undefined where none is.
 */
export function followOf(target: MediumTarget, followed: readonly Follow[]): Follow | undefined {
  if (target.follow !== undefined) return target.follow ?? undefined;
  const medium = identityOf(target);
  return medium === null ? undefined : ofTheSameMedium({ ...medium, title: target.title }, followed)[0];
}

/**
 * What every card says of one question, where they all say the same.
 *
 * SEVERAL JOURNEYS SAY SEVERAL THINGS: one's state is not the show's, and it is said on its own line of their list.
 *
 * @param cards The cards.
 * @param asked What is read off one.
 * @returns The one answer, or null where there is none, or where they differ.
 */
function sharedBy<Answer>(cards: readonly QueueCard[], asked: (card: QueueCard) => Answer | null): Answer | null {
  const said = new Set(cards.map(asked));
  const [only] = said;
  return said.size === 1 ? only : null;
}

/**
 * Where one card stands, as the panel's chip says it.
 *
 * @param card The card, or what is read of one.
 * @returns The words, or null for a card on no ladder.
 */
function standingOf(card: Pick<QueueCard, "ladder"> & Partial<QueueCard>): string | null {
  // A DOWNLOAD COMPLETE THE TRIAGE LEAVES ALONE (seeding only, or not this instance's): its panel says the reason its
  // card says, never the rung « copie… » as one under way, and offers no identification — no folder stands behind it.
  // HELD BY THE PAUSE, OR BY ITS FOLDER: « en cours d'acquisition » stood over a journey the pause had stopped.
  const left = triageWait(card) ?? heldUp(card);
  if (left !== null) return i18next.t(`surfaces.ladder.causeShort.${left}`);
  // A FILM THAT IS NOT OUT YET (row 813): the panel says the date its card says.
  if (card.releaseDate != null || card.releaseUndated === true) return awaitedReleaseLabel(card);
  const ladder = card.ladder;
  if (ladder === undefined || ladder.length === 0) return null;
  // THE CARD'S OWN WORDS: releases that all failed the profile read « hors profil », not « rien trouvé ».
  if (card.foundNothing) return nothingToTakeWord(card, i18next.t);
  const rung = ladder[currentRung(ladder)];
  return rungStanding(rung);
}

/** Whether a card stands on a step that stopped. What holds it, or a search that found nothing, is no failure. */
function stoppedOn(card: QueueCard): boolean {
  const ladder = card.ladder ?? [];
  if (ladder.length === 0 || card.closure != null || card.foundNothing || triageWait(card) !== null || heldUp(card) !== null) return false;
  const rung = ladder[currentRung(ladder)];
  // A MATCH TO CONFIRM ASKS HIM, and is drawn as what waits.
  return rung.state === "blocked" && !asksSomebody(rung) && !goesOnAlone(rung);
}

/** Whether a card's ladder has not passed its last rung. */
const isInFlight = (card: Pick<QueueCard, "ladder"> | undefined): boolean => {
  const ladder = card?.ladder;
  return ladder !== undefined && ladder.length > 0 && ladder[ladder.length - 1].state !== "done";
};

/**
 * Gathers what is true about one medium.
 *
 * THE FALLBACK CHAIN IS THE ENGINE'S, unchanged: a follow if one is watched, an
 * incomplete series if the library holds one with holes, and otherwise a
 * synthetic record saying the medium is up to date. A panel opened about a
 * medium nobody follows still has facts to state.
 *
 * Args:
 *     addressed: What the panel is about, resolved from its address — a bare title names every card
 *         and follow of that title (`media:<title>`).
 *     cache: What the query cache holds.
 *
 * Returns:
 *     The facts, or null while the follows have not landed — the one read this
 *     panel cannot draw without.
 */
export function followFacts(addressed: string | MediumTarget, cache: PanelCache): FollowFacts | null {
  const subject = typeof addressed === "string" ? titleTarget(addressed) : addressed;
  const { title } = subject;
  const followed = cache.held<Follow[]>(followsQuery().queryKey);
  // A LIBRARY FOLDER SAYS WHAT ITS OWN ROW SERVES (the auditor's round 2 on torrent-mate#1416, point 5): its
  // membership is the row it was drawn from, and no incomplete show nor follow of its TITLE is its own.
  const folder = subject.libraryFolder;
  // NOT BEFORE WHAT IT STATES HAS LANDED: a panel drawn without the membership
  // or the incomplete shows says « not in the library » and « complete » about
  // a medium it simply has not asked about yet.
  const membership: Membership | undefined = folder !== undefined
    ? { inLibrary: true, kind: folder.kind } as Membership
    : cache.held<Membership>(membershipOf(subject).queryKey);
  const incompleteAnswer = folder !== undefined ? [] : cache.held<IncompleteRow[]>(incompleteShowsQuery.queryKey);
  if (followed === undefined || membership === undefined || incompleteAnswer === undefined)
    return null;
  // THE SERVED ANSWERS, every one of them: the incomplete shows, the
  // membership and the seasons are read from the cache the layer fills, never
  // from a copy the layer does not write.
  // THE SHOW'S ROW BY ITS IDENTITY: two shows may share a title.
  const own = identityOf(subject);
  const incompleteShow = own === null ? undefined
    : ofTheSameMedium({ ...own, kind: "show", title }, incompleteAnswer.map((show) => ({ ...show, kind: "show" })))[0];
  const scenario = String(store.read().state.scen) === "loaded" ? "loaded" : "";
  const answer = cache.held<AcquisitionQueue>(queueKey(scenario));
  // THE CARDS THE ADDRESS NAMES, by the id it carries (served-state P2): a card's panel reads its
  // own card, never the first card of its title.
  const stops = answer ? answeringStops(answer, subject.own) : [];
  const journeys = journeysOf(answer, { title, ids: own?.ids, kind: own?.kind ?? null }, subject.own);
  // SEVERAL JOURNEYS UNDER WAY: none of them speaks for the show. What one alone says is said on its own line of their
  // list; an act of « À traiter » stays here where ONE is stopped, and names it.
  const several = journeys.cards.length > 1;
  const todo = several && stops.length > 1 ? undefined : stops[0];
  const arrival = answer?.arrivals.find(subject.own);
  // THE CLOSED TUNNEL THE TOUCHED CARD STANDS FOR, not yet seen — beside a new
  // one, when the medium came back (Q8). BY ITS JOURNEY'S ID, never its title: a pack
  // and an episode of it closed together are two closures of one title (M1). READ OFF
  // THE ANSWER HELD NOW, not the card the panel opened on: a tunnel that closes under an
  // open panel redraws it (dev audit 2, E5).
  const closures = stops.filter((one) => one.closure != null);
  const closed = (several && closures.length > 1 ? undefined : closures[0])
    ?? (subject.card?.closure != null ? subject.card : undefined);
  const acquisition = several ? undefined : todo ?? (answer ? inFlightCards(answer).find(subject.own) : undefined);
  // A MEDIUM IN FLIGHT IS NOT « À JOUR » NOR « ACQUIS »: until its ladder's last
  // rung is passed it is being acquired, at the rung its card stands on.
  const standingCards = several ? journeys.cards : acquisition === undefined ? [] : [acquisition];
  const triageReason = sharedBy(standingCards, triageWait);
  const heldReason = sharedBy(standingCards, heldUp);
  const standing = standingCards.length > 0 ? sharedBy(standingCards, standingOf)
    : arrival === undefined ? null : standingOf({ ladder: arrival.ladder });
  const nothingFound = plexFoundNothing(todo?.plexMatch);
  const inFlight = several ? journeys.cards.some(isInFlight) : isInFlight(acquisition ?? arrival);
  const ended = several ? journeys.cards.every((card) => card.closure != null) : closed !== undefined;
  const carried = (acquisition ?? arrival ?? journeys.cards[0] ?? subject.card)?.kind
    ?? membership.kind ?? subject.identity?.kind ?? null;
  // THE FOLLOW THE ADDRESS NAMES, served — a card's panel reads its own medium's follow, by key, never
  // another medium's of the same title (served-state P2); a bare title looks it up by title.
  const read = followOf(subject, followed);
  const served = read === undefined ? undefined : withStops([read], answer)[0];
  const known = carried !== null || served !== undefined || incompleteShow !== undefined;
  const follow: FollowSubject =
    served ??
    (incompleteShow === undefined ? undefined : {
      title: incompleteShow.title, kind: "show", year: "", status: "to_grab",
      owned: incompleteShow.owned, aired: incompleteShow.aired, ids: own?.ids ?? undefined,
    }) ??
    // THE KIND IS THE MEDIUM'S OWN: its acquisition card carries it — a film
    // added by hand and still in flight was drawn as a series (B-612) — else
    // the library answers it for this very title (B-581), and a series only
    // when one of them says so. A release dropped by hand in the ingest
    // directory is served `kind: null` (nothing says it, row 106) and the
    // library does not know it: it draws no seasons, as a film does — « Série · —
    // épisodes » and « Aucune donnée de saison » were claims nothing made (row
    // 147) — and `kindKnown` is false, so the panel says no « Film » either
    // (row 529). The server types what a name or a directory says (`kind`).
    {
      title,
      kind: carried ?? "movie",
      ids: own?.ids ?? undefined,
      year: folder?.year ?? "",
      status: inFlight ? "acquiring" : "up_to_date",
    };
  // A CARD'S OWN IDENTITY, where the address names a card: never what a cached read says of its title.
  // A LIBRARY FOLDER HAS NONE: its title names it in `libraryFolderTarget` alone, never another item's identity.
  const identity = folder !== undefined ? null : follow.ids ?? own?.ids;
  const address = providerAddress(identity, follow.kind);
  // THE KIND ONLY WHERE SOMETHING SAYS IT: the fall-back that draws an unidentified release as a film names none, and
  // without one there is no sheet to lead to.
  const sheetTarget = identityTarget(identity, known ? follow.kind : own?.kind);
  const seasonsAnswer = address
    ? cache.held<SeasonsAnswer>(seasonsQuery(address.provider, address.id, address.kind).queryKey)
    : undefined;
  // THE SHEET THE MEDIA SCREEN READS, when the cache holds it: what the provider's catalogue lists.
  const sheet = address
    ? cache.held<{ seasons?: CatalogueSeason[] } | null>(mediaSheetQuery(address.provider, address.id, address.kind).queryKey)
    : undefined;
  const isFollowed = served !== undefined;
  // A FOLLOWED SERIES READS THE ENGINE'S OWN COMPLETENESS (NE-DOIT-PAS-1): the
  // Médiathèque sheet reads the same answer, so the two cannot disagree. A
  // medium nobody follows keeps the figures its seasons read crosses.
  // UNDER THE FOLLOW'S OWN TITLE, where the season block reads it and a season's act invalidates it: the library, or
  // a card, may title the same show otherwise.
  const completeness = isFollowed
    ? cache.held<FollowCompleteness>(completenessQuery(followKeyOf(follow)).queryKey)
    : undefined;
  const seasons = (isFollowed ? completenessHeld(completeness) : seasonsHeld(seasonsAnswer))
    .slice()
    .sort((one, other) => other[0] - one[0]);
  const isFilm = follow.kind === "movie";
  // INCOMPLETE IS WHAT NOTHING BRINGS: with the rest on its way, « Chercher ce qui manque » searched for nothing.
  const incomplete = incompleteShow !== undefined && seasonStanding({
    aired: incompleteShow.aired, held: incompleteShow.owned, onItsWay: incompleteShow.onItsWay }).missing > 0;
  const inLibrary = incompleteShow !== undefined || membership.inLibrary;
  const queue = queueNow();
  const toTake = queue.takeable.some(subject.own);
  // A WHOLE SEASON'S RECOVERY OF IT, running — the journey « Voir le parcours » opens first.
  const recovery = answer ? liveCards(answer).find((one) => subject.own(one) && one.season != null
    && one.episode == null) : undefined;
  // WHAT MAY BE OFFERED « Suivre »: an arrival, or a season asked once — a
  // one-off acquisition of a series nobody follows (round 10 Q2).
  // THE CARD WHOSE JOURNEY « Voir le parcours » OPENS: the season's recovery first (Q14 = A), else any card
  // the queue serves the medium — one still waiting to be taken has its own ladder, its journey.
  const ladderCard = recovery ?? acquisition ?? arrival ?? subject.card
    ?? everyCard(answer, stagingHeld(cache.held<Staging>(currentStagingQuery().queryKey))).find(subject.own);
  // THE JOURNEY A DECISION NAMES, where no card does: by the medium's identity, else — a folder no medium is known
  // for — by the path the panel is named by. Never by a title.
  const decided = () => {
    const decisions = cache.held<Decisions>(DECISIONS_QUERY.queryKey);
    const byIdentity = own?.ids == null || !Array.isArray(decisions?.settled) ? null : settledDecisionOf(decisions, { title, ids: own.ids, kind: own.kind ?? follow.kind });
    return byIdentity?.journeyId ?? decisionJourneyOf(decisions, title);
  };
  const offered = arrival ?? standingCards.find((card) => ASKED_ONCE.has(card.requester?.via ?? ""));
  const resolvable = queue.blocked.concat(queue.stuck ?? []);
  // « RÉSOUDRE » IS THE CARD'S FOOT'S OWN DERIVATION (R43, one card, one behaviour): a card the triage leaves alone
  // is read, never resolved (`causeOf`). NOR IS ONE THAT WAITS ON A DISK OR A SERVICE: there is no identity to choose,
  // and the act led the panel of a medium that goes on by itself.
  const blockedOwn = resolvable.filter(subject.own).filter((one) => causeOf(one) === "resolve");
  // A REFUSED IDENTIFIER IS CORRECTED IN TRACKERS: such a card has no identity to pick.
  const resolving = blockedOwn.filter((one) => !keyRefusedOnly(one) && one.criteriaUnreadable !== true);
  const toResolve = resolving.length > 0;
  const toProfile = toResolve && resolving.every(opensProfile);
  // EVERY RELEASE OF THE LAST SEARCH WAS REFUSED, and by what: the card's own answer, else its follow's.
  // OF SEVERAL JOURNEYS, THE ONE THAT IS REFUSED; where several are, the follow's own last search answers.
  const refusedCards = journeys.cards.filter((card) => card.allFiltered === true || card.searchRefusals !== undefined);
  const refusedCard = several ? (refusedCards.length === 1 ? refusedCards[0] : undefined) : acquisition;
  const allRefused = refusedCard?.allFiltered === true || (served?.allFiltered === true && !toTake);
  const lastRefusals = refusedCard?.searchRefusals ?? served?.searchRefusals;
  const setAsideOwn = answer ? setAsideCards(answer).filter(subject.own) : [];
  const taking = queue.takeable.filter(subject.own);
  const asking = stops.filter((one) => asksAudio(one.failedReason) || asksYear(one.failedReason));
  // WHAT AN ACT IS OF, where its card is not the only one the panel stands for.
  const itemOf = (cards: readonly QueueCard[], among: number) => (cards.length === 1 && among > 1 ? journeyItem(cards[0]) : null);
  // ONE FIGURE (row 754, § 13): the sheet's, Incomplets' — held among what aired, over what aired. A season with no
  // aired count adds to neither side; what is held outside the count is said apart (`apart`), never added to it. With
  // no season dated anywhere there is no denominator, and the held count is said alone, in words (row 628).
  // A medium nobody follows prints the seasons read's own tally, the server's « Incomplets » figure (row 801).
  const { owned: held, aired } = seasonTally(seasons, isFollowed ? null : seasonsAnswer?.tally);
  const apart = apartOf(seasonsAnswer).total;
  const moving = acquisition ?? (several ? undefined : arrival);
  const drawn: FollowFacts["drawn"] = todo !== undefined ? { card: todo, list: "todo" }
    : setAsideOwn.length === 1 ? { card: setAsideOwn[0], list: "aside" }
    : moving !== undefined ? { card: moving, list: "now" } : undefined;
  return {
    ...(drawn === undefined ? {} : { drawn }),
    follow,
    seasons,
    apart,
    seasonsPending: !isFilm && ((address !== null && seasonsAnswer === undefined) || (isFollowed && completeness === undefined)),
    catalogue: knownCatalogue(sheet?.seasons),
    isFilm,
    // « ACQUIS » AND « À JOUR » ARE SAID OF WHAT THE LIBRARY HOLDS: a follow the account may see no more left its panel
    // on the fall-back above, « Acquis » beside « 0 / 46 ».
    statusKnown: served !== undefined || incompleteShow !== undefined || inFlight || standingCards.length > 0 || ended
      || (membership.inLibrary && (follow.kind === "movie" || held >= aired)),
    kindKnown: known,
    incomplete,
    isFollowed,
    // SEVERAL SEASONS ASKED ONCE are one request: any card of it says so.
    askedOnce: !isFollowed && (several ? journeys.cards : acquisition === undefined ? [] : [acquisition]).some(askedOnce),
    inLibrary,
    // A CLOSED TUNNEL SAYS « CLOS », as its card does — never the rung it
    // stopped on, which reads as one still running.
    // AND A CHECK PLEX FOUND NOTHING IN never reads « vérifié dans Plex » alone (NE-DOIT-PAS-1):
    // its card's own words.
    stage: ended
      ? i18next.t("surfaces.ladder.closed")
      : triageReason !== null
      ? standing
      : !isFollowed && inFlight
      ? nothingFound && !several && standing !== null ? plexChip(todo?.plexMatch, standing) : standing
      : null,
    stageStopped: !isFollowed && sharedBy(standingCards, stoppedOn) === true,
    triageWait: triageReason,
    heldUp: heldReason,
    toTake,
    toResolve,
    toProfile,
    keyRefused: blockedOwn.some(keyRefusedOnly),
    criteriaUnreadable: blockedOwn.some((one) => one.criteriaUnreadable === true),
    profileHelps: liftedByProfile(lastRefusals),
    costDoor: allRefused ? costDoor(lastRefusals, i18next.t) : null,
    // NOT ONLY WHERE THE LAST SEARCH REFUSED THEM: the releases kept outlive one that concludes nothing.
    toPick: !toTake && waitsForAPick(lastRefusals),
    costDoorBeside: allRefused ? costDoorBesideProfile(lastRefusals, i18next.t) : null,
    // THE SAME CARD, THE SAME ANSWERS: what « À traiter » offers at a card's
    // foot, its panel offers too (R43, one card, one behaviour).
    plexMatch: todo?.plexMatch !== undefined,
    plexTitleSuspect: plexTitleSuspect(todo?.plexMatch),
    plexNotFound: nothingFound,
    plexNoSection: plexNoSection(todo?.plexMatch),
    tunnelError: stops.some((one) => one.failedStep !== undefined),
    asksAudio: stops.some((one) => asksAudio(one.failedReason)),
    asksAnother: stops.some((one) => asksAnother(one.failedReason)),
    holdsTooShort: stops.some((one) => tooShort(one.failedReason) && one.acquisitionId != null),
    asksYear: stops.some((one) => asksYear(one.failedReason)),
    abandonedInPlace: stops.some(abandonedInPlace),
    typedYear: stops.some((one) => one.typedYear !== undefined),
    failures: failuresOf(answer, subject, several),
    // OVER EVERY ANSWERING CARD, in error or not: beside a card of another folder, the panel names
    // none, so « Abandonner » opened from that other card moves no folder.
    errorMedium: oneRemovalOf(stops, subject),
    setAsideMedium: answer ? oneRemovalOf(setAsideCards(answer), subject) : null,
    setAsideJourneyId: answer ? oneIdOf(setAsideCards(answer), subject, "journeyId") : null,
    resolveMedium: oneMediumOf(resolving, subject),
    resolveJourney: oneIdOf(resolving, subject, "journeyId"),
    closure: closed === undefined ? null : closed.title,
    journeyId: oneIdOf(stops, subject, "journeyId"),
    closureJourneyId: closed?.journeyId ?? null,
    closureSeen: closed?.closure?.seenAt !== undefined,
    // THE FOLLOW'S OWN KEY, read off the follow the panel is about — a served follow carries its identity — or,
    // for a medium nobody follows that waits to be taken, the key its one takeable card serves.
    followKey: followKeyOf(follow) ?? oneKeyOf(queue.takeable, subject),
    takeAcquisitionId: oneIdOf(queue.takeable, subject, "acquisitionId"),
    setAside: setAsideOwn.length > 0,
    hasSheet: Object.keys(sheetTarget).length > 0,
    sheetTarget,
    // THE SAME OFFER THE CARD'S FOOT MAKES, from the same derivation (R43).
    followOffer: offered !== undefined && followOffered(offered, followed) ? offered.ids ?? null : null,
    // ONLY ONCE THE QUEUE ANSWERED: unread, nobody can say the title was not asked for already.
    absent: !isFollowed && !inLibrary && answer !== undefined && ladderCard === undefined && closed === undefined
      && standingCards.length === 0 && !toTake && !toResolve ? subject.identity?.ids ?? null : null,
    // AND A FOLLOW SEVERAL ACCOUNTS ASKED FOR says who (round 9 Q16), where no
    // card of it stands in a list to say it.
    // SEVERAL SEASONS ASKED say who asked, once: never the season of the first one.
    origin: several
      ? [...new Set(journeys.cards.map((card) => originLine(card, true)))].filter(Boolean).join(" · ") || null
      : acquisition
      ? originLine(acquisition) ?? null
      : (follow.requesters?.length ?? 0) > 1 ? originLine({ requesters: follow.requesters }) ?? null : null,
    // NO CARD: its decision's, read by title until P3 keys decisions by id.
    journey: ladderCard !== undefined ? ladderIdOf(ladderCard) : subject.card === undefined ? decided() : null,
    journeys,
    stopItem: itemOf(stops, journeys.cards.length),
    closureItem: itemOf(closures, journeys.cards.length),
    takeItem: itemOf(taking, journeys.cards.length),
    resolveItem: itemOf(resolving, journeys.cards.length),
    setAsideItem: itemOf(setAsideOwn, journeys.cards.length + setAsideOwn.length),
    askingJourney: asking.length === 1 ? ladderIdOf(asking[0]) : null,
    ended,
    acquisitionCard: acquisition,
    // ONE DERIVATION: the card's fraction, the header's, and the sum of the
    // season headers all read this computation.
    // A SHOW NEITHER HELD NOR FOLLOWED HAS NO FRACTION: its seasons are its provider's list, and « 0/158 » reads as a hole.
    fraction: isFilm
      ? null
      : !isFollowed && !inLibrary && held === 0
      ? UNKNOWN_FRACTION
      : seasons.length
        ? heldOverTotal(held, aired)
        : (followFraction(follow) ?? UNKNOWN_FRACTION),
  };
}
