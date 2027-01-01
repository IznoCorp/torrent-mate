// A medium's card on the acquisition surfaces — « En cours », « Suivis »,
// « Découvrir » and the add screen — composed from the card's markup spelling.
//
// ONE CARD, ONE BEHAVIOUR (R41–R46). The poster opens the media sheet; the body
// opens the panel. A title no sheet stands behind wears a FOLDER instead, which
// addresses the folder's own panel and nothing else, and the card says it is not
// a medium.
//
// NO HANDLER IS ATTACHED HERE. The document-level delegation answers
// `data-mediasheet` and `data-panel` on the button tapped, which is
// why every attribute below is one the delegation reads.
import { mediumNamed, numberSaid, } from "../../lib/medium-named";
import { readsAlike } from "../../lib/same-medium";
import { TRIAGE_WAITS, asksSomebody, awaitsRelease, ladderIdOf, plexCheckOwed, seasonCode, standsFor, type LostSeed, type TrackerOutage } from "../../lib/arrival-slots";
import { grabFailedSentence, heldPickSentence, nothingToTakeWord, refusalVerdict, episodesAloneSaid, episodesAloneWaitSaid } from "../../lib/follow-outcome";
import { icons } from "../../lib/shell-doors";
import i18next from "i18next";
import { sheetLinkAttributes, providerAddress } from "../../lib/held-identity";
import { mediumAddress } from "../../lib/medium-address";
import { initials } from "../../lib/titles";
import { cardMarkup } from "../../ui/card-markup";
import type { StripCell, StripState } from "../../ui/card";
import { dateLabel, dayOf, isToday, momentOf, timeOfDay } from "../../lib/clock";
import { escapeMarkup } from "../../ui/markup";
import { posterArtworkMarkup } from "../../ui/poster";
import { posterFallback } from "../../ui/variants";
import { posterArtwork } from "../../lib/engine-drawing";
import { trackerName } from "../../lib/tracker-name";
import { awaitedUndatedSentence } from "./follow-vocabulary";
import { richTextMarkup } from "./rich-text";
import { originRow, footRow } from "./variants";
import { currentRung, rungName } from "../../lib/current-rung";
import { sizeOf } from "../../lib/byte-size";
import { downloadCardLine, downloadSentences, downloadShare, downloadStep } from "../../lib/download-standing";
import { filingCardLine, filingLine, filingShare } from "../../lib/filing-progress";
import { notAskedSaid } from "../../lib/not-asked";
import { wholeSeasonSaid } from "../../lib/whole-season";
import { tracksSaid } from "../../lib/real-tracks";
import { withheldSince } from "../../lib/replacement-withheld";
import type { Right, Rights } from "../../lib/rights";
import { CLOSED_TONE, closureMarkup, closureWords } from "./closure-markup";
import { requesterName } from "../../lib/co-followers";
import type { Schemas } from "../../lib/contract-schemas";
import { lacksSentences } from "../../lib/lacks";
import { asksAudio, isStop, namesArchives, namesFolderTaken, reasonInWords, shortReasonInWords, stopInWords } from "../../lib/reasons";
import type { TriggerHold } from "./trigger-wait";


/** One rung of a card's ladder, as the card reads it. */
type Rung = {
  rung: string;
  state: StripState;
  reason?: string;
  /** When it was passed, or set aside — epoch seconds, the card words it (K4b-G3). */
  at?: number | null;
  /** For a ratio deferral, the tracker it is under, and that tracker's own threshold. */
  tracker?: string | null;
  minimumRatio?: number | null;
  /** For a ratio deferral, the torrent's ratio as the deferral read it. */
  ratio?: number | null;
  /** For an unreachable provider, its name; for a full library, the bytes needed. */
  provider?: string | null;
  size?: number | null;
  /** For a disk waited on, its name (several, separated by a comma), and what is wrong with it. */
  disk?: string | null;
  diskState?: Schemas["JourneyStage"]["diskState"];
  /** For a torrent client that answers and refuses the engine: its sign-in, or its address, banned for a while. */
  clientRefusal?: Schemas["JourneyStage"]["clientRefusal"];
  /** Who lifts a stopped rung: the engine (`auto`) or his hand — the engine's word (BK1). */
  resumes?: "auto" | "hand" | null;
  /** On « téléchargement », why and since when the reswitch holds the dead download's replacement back (row 954). */
  replacementWithheld?: Schemas["ReplacementWithheld"] | null;
  /** On « rangé » while its copy onto a disk runs: where that copy stands. */
  filing?: Schemas["FilingProgress"];
  /** On « téléchargement » while it is not done: where the download stands. */
  download?: Schemas["DownloadStanding"];
};
/** A medium as an acquisition list holds one, in the engine's field names. */
export type MediumCard = {
  title: string;
  /**
   * The ids the server serves for the card, which its acts address by (served-state P1): the wanted row
   * (null for a direct add), the tunnel (null until one carries the card) and the staged folder.
   */
  acquisitionId?: string | null;
  journeyId?: string | null;
  mediaId?: string | null;
  k?: string;
  /** What the medium is, as the queue serves it — `k` where a list writes it for the drawing. */
  kind?: string | null;
  secondaryLine?: string;
  reason?: unknown;
  f?: string;
  chip?: { tone: string; text: string } | null;
  note?: number | string;
  caption?: string;
  fresh?: boolean;
  /**
   * The match Plex made, when it waits for the operator's confirmation — or, `found` false, the title
   * held and searched, Plex showing no item for the folder.
   */
  plexMatch?: Omit<Schemas["PlexMatch"], "ids"> & { ids?: Schemas["PlexMatch"]["ids"] };
  /** The Plex check under way: since when, and until when at the latest. */
  plexCheck?: Schemas["PlexCheck"];
  /** Who asked for it, and where: a follow of theirs, or a direct add. */
  requester?: { name: string; via: string };
  /** EVERY account that asked for it (round 9 Q16), each with where IT asked — the line names them all. */
  requesters?: { id: string; name: string; via?: string; removed?: boolean }[];
  /** Put in the staging area by hand: nobody asked, and its subtitle says so. */
  droppedByHand?: boolean;
  /** The medium's ladder — the same list its journey sheet reads. */
  ladder?: Rung[];
  withoutPoster?: boolean;
  overview?: string;
  panel?: string;
  poster?: string | null;
  /** The provider identifiers — null for a title no sheet stands behind. */
  ids?: Record<string, number | string> | null;
  /** The season and the episode the acquisition is of, as the engine serves them. */
  season?: number | null;
  episode?: number | null;
  /** Every episode or video its staged folder holds, when the folder holds more than this journey's own. */
  folderHolds?: string[];
  /** Every journey at rest on its folder, itself among them, where one card stands for several. */
  folderJourneys?: Schemas["FolderJourney"][];
  /** What its files really hold, where that differs from what was asked or announced. */
  tracksRead?: Schemas["TracksRead"];
  /** What its scrape, though it passed, left for a person. */
  remarks?: Schemas["StepReason"][];
  /** Who launched it: a person's ask, or the engine's own rule — null when not known. */
  trigger?: "manual" | "automatic" | null;
  /** The pipeline step a tunnel error stopped on. */
  failedStep?: string;
  /** That step's own reason and its facts, where its refusal said one (row 949). */
  failedReason?: Schemas["StepReason"] | null;
  /** What its scrape could not put in place, or put for want of better: no failure. */
  lacks?: Schemas["StepReason"][];
  /** Its last search concluded and nothing is being grabbed: none found, or none passes the profile (row 585, 616). */
  foundNothing?: boolean;
  /** Releases exist and his profile rejects every one (with `foundNothing`): the card says it in words (row 616). */
  allFiltered?: boolean;
  /** Every tracker refused its last search for the identifier given: the block says why ([888]). */
  trackerKeyRefused?: boolean;
  /** When its own cadence tier makes its next search due, epoch seconds (row 585). */
  nextSearchAt?: number | null;
  /** Its film's release date, while it is ahead and the request waits on a search: no search before it (row 813). */
  releaseDate?: string;
  /** What its request asked for, when its medium was identified as another: the card is the medium identified's. */
  askedFor?: string;
  /** What the release taken names, when it is another film than the one asked for. */
  takenInstead?: string;
  /** Why the engine asked its season whole. */
  wholeSeason?: Schemas["WholeSeason"];
  /** Its film is announced with no release date (row 813). */
  releaseUndated?: boolean;
  /** With it: the provider was not asked for the date yet. */
  releaseUnread?: boolean;
  /** Why the release a person picked for it was not taken, while its row is held for that pick. */
  pickHeld?: Schemas["HeldPick"];
  /** Why it still waits after a grab that took nothing, or after a download that ended before its time. */
  grabFailed?: Schemas["GrabFailure"];
  /** This acquisition also takes a release subtitled in French: the exception a person asked for it alone. */
  subtitlesAccepted?: boolean;
  /** What its OWN last search found and which demand refused it (row 886). */
  searchRefusals?: Schemas["SearchRefusals"];
  /** The environment schedules no search: the verdict promises none (the tab says it, from the scheduler's answer). */
  searchStopped?: boolean;
  /** The tunnel's closure, to read (Q8, Q9), or settled for everybody (`seenAt`). */
  closure?: { reason: string; at: number; winner: string | null; folderGone?: boolean; libraryFolder?: boolean } | null;
};

/** The foot a section offers for its own action. */
export type MediumCardFoot = {
  label: string;
  solid?: boolean;
  attributes?: Record<string, string>;
  /** Set on a door that only shows the account something: a card with no other foot is not its to settle. */
  reads?: true;
};

/** A foot that is a door: it always carries where it leads. */
type DoorFoot = MediumCardFoot & { attributes: Record<string, string> };

/**
 * Marks a door as one to read, for an account that settles nothing behind it.
 *
 * @param rights What the account may do.
 * @param settles The rights that settle what the door leads to, any one of them.
 * @returns The mark, or nothing where the account holds one.
 */
export function readUnless(rights: Rights, settles: readonly Right[]): { reads?: true } {
  return rights.holdsAny(settles) ? {} : { reads: true };
}

/**
 * The tone a rung's name is drawn in, by the rung's state. A rung that WAITS
 * reads neutral: the waiting tone as a chip's words does not hold its contrast
 * on the light theme, and the rung's name says the wait itself.
 */
const RUNG_TONE: Record<StripState, string> = {
  done: "success",
  now: "info",
  waiting: "neutral",
  asks: "neutral",
  blocked: "danger",
  aside: "neutral",
  skipped: "neutral",
  pending: "neutral",
};

// The tone of what is announced and not there yet, as a follow's « annoncé » is drawn.
const UPCOMING_TONE = "upcoming";

/** The tone of a Plex check waiting on an answer, on a card and in its panel alike. */
export const AWAITING_ANSWER_TONE = RUNG_TONE.waiting;

// The rung a search stands on: a tracker's outage holds it there, said in its own words.
const SEARCHED_RUNG = "searched";
// The reason a rung waits for the operator's answer rather than for his hand — the contract's token (K4b-G8).
const TO_CONFIRM = "plex_match";
// The reasons a complete download is left alone by: the triage's and the arrival watch's (one set, one reading).
const TRIAGE_REASONS = TRIAGE_WAITS;
// The engine's token for a ratio deferral.
const RATIO_DEFERRAL = "ratio_below_threshold";
// Where a door lands: the Trackers page, its « Trackers » tab, the tracker named
// after the separator; Système, the section named by the dial.
const TRACKERS_PAGE = "trackers";
const TRACKERS_TAB = "trackers";
const DIAL_SEPARATOR = ":";
const SYSTEM_PAGE = "sys";

/**
 * Whether Plex matched the folder to nothing, so there is nothing to confirm — the title it carries is the one
 * held and searched: it shows no item for it (contract `PlexMatch.found`), or lists one it did not recognise.
 *
 * @param match The card's Plex match, if it carries one.
 * @returns True when Plex found nothing.
 */
export function plexFoundNothing(match: { found?: boolean; recognised?: boolean } | null | undefined): boolean {
  return match?.found === false || plexUnrecognised(match);
}

/**
 * Whether Plex lists the folder's item and recognised it as nothing (contract `PlexMatch.recognised`): the name it
 * shows is the file's own, never another medium's.
 *
 * @param match The card's Plex match, if it carries one.
 * @returns True when Plex did not recognise it.
 */
export function plexUnrecognised(match: { recognised?: boolean } | null | undefined): boolean {
  return match?.recognised === false;
}

/**
 * Whether no section of Plex covers the filed folder (contract `PlexMatch.noSection`): no scan will show it, so
 * « Corriger » has nothing to match; the check runs again once a section covers it.
 *
 * @param match The card's Plex match, if it carries one.
 * @returns True when none does.
 */
export function plexNoSection(match: { noSection?: boolean } | null | undefined): boolean {
  return match?.noSection === true;
}

/**
 * What a Plex check that waits for its reader says beside its rung.
 *
 * @param match The card's Plex match, if it carries one.
 * @param rung The rung's name.
 * @returns The words.
 */
export function plexChip(match: { found?: boolean; recognised?: boolean; noSection?: boolean } | null | undefined, rung: string): string {
  return i18next.t(plexUnrecognised(match) ? "surfaces.ladder.unrecognised"
    : plexNoSection(match) ? "surfaces.ladder.noSection"
    : plexFoundNothing(match) ? "surfaces.ladder.notFound" : "surfaces.ladder.toConfirm", { rung });
}

/**
 * Whether Plex holds the identifier the library holds under another title (contract
 * `PlexMatch.titleSuspect`): the match is the right one, so there is nothing to correct — only to confirm.
 *
 * @param match The card's Plex match, if it carries one.
 * @returns True when the match differs by its title alone.
 */
export function plexTitleSuspect(match: { titleSuspect?: boolean } | null | undefined): boolean {
  return match?.titleSuspect === true;
}

// What the server joins the names of several silent trackers with, on the one field it serves.
const TRACKERS_JOINED = ", ";

/**
 * The trackers a stopped rung names.
 *
 * @param rung The rung.
 * @returns Their names; none where it names none.
 */
function trackersOf(rung: Rung): string[] {
  return rung.tracker ? rung.tracker.split(TRACKERS_JOINED) : [];
}

/** A door: its words, the right that opens the page it lands on, those that settle what stands there, where it lands. */
type Door = { label: string; right: Right; settles: readonly Right[]; attributes: (rung: Rung) => Record<string, string> | undefined };

// To the tracker the block names, its panel up — none where the rung names none.
const TRACKER_DOOR: Door = {
  label: "screens.acquisition.ratioReasonTracker",
  right: "trackers.view",
  // ITS KEY, ITS THRESHOLDS AND ITS SEARCH are settings; its torrents are controlled.
  settles: ["configuration.write", "trackers.control"],
  attributes: (rung) => {
    const named = trackersOf(rung);
    if (named.length === 0) return undefined;
    // SEVERAL ARE NO ONE TRACKER'S PANEL: the tab lists them all, each saying its outage.
    const dial = named.length === 1 ? `${TRACKERS_TAB}${DIAL_SEPARATOR}${named[0]}` : TRACKERS_TAB;
    return { "data-go": TRACKERS_PAGE, "data-dial": dial };
  },
};
// To Système, one of its sections in view.
const systemDoor = (label: string, section: string, settles: readonly Right[]): Door => ({
  label,
  right: "system.view",
  settles,
  attributes: () => ({ "data-go": SYSTEM_PAGE, "data-dial": section }),
});
const DISKS_DOOR = systemDoor("screens.acquisition.blockDisks", "disks", ["library.delete", "configuration.write"]);
const DEPENDENCIES_DOOR = systemDoor("screens.acquisition.blockDependencies", "dependencies", ["configuration.write", "pipeline.control"]);

/**
 * WHERE EACH EXTERNAL CAUSE IS SETTLED (Q7, « où elle se règle »;
 * maquette-blocked § 1.3): one table, cause token → door. The ratio's door,
 * generalised to every cause the engine lifts on its own.
 */
const DOORS: Readonly<Record<string, Door>> = {
  ratio_below_threshold: TRACKER_DOOR,
  tracker_unreachable: TRACKER_DOOR,
  insufficient_space: DISKS_DOOR,
  content_missing: DISKS_DOOR,
  library_full: DISKS_DOOR,
  provider_unreachable: DEPENDENCIES_DOOR,
  plex_unreachable: DEPENDENCIES_DOOR,
  client_unreachable: DEPENDENCIES_DOOR,
};

/**
 * Where a card stands on its ladder: the strip's cells, unlabelled, and the
 * current rung named in words after its figure, on the line where it has the
 * full width (§12).
 *
 * A RUNG WAITING ON HIS ANSWER is not drawn done: its word says it waits for
 * him, in the waiting tone.
 *
 * @param ladder The medium's rungs.
 * @returns The strip, the figure and the current rung's chip.
 */
/**
 * The door of a card stopped by an external cause: the card's foot ALONE
 * (DECIDED 6), a link to where the cause is settled. A link, not an act: it is
 * drawn when the account may open the page it lands on, and only then (§ 17) —
 * the cause and the lift are drawn either way.
 *
 * @param medium The card's row.
 * @param rights What the account may do.
 * @returns The door, or undefined for a card no external cause stops.
 */
export function blockDoor(medium: Pick<MediumCard, "ladder" | "foundNothing">, rights: Rights): MediumCardFoot | undefined {
  if (!medium.ladder || medium.ladder.length === 0) return undefined;
  const rung = medium.ladder[currentRung(medium.ladder, { foundNothing: medium.foundNothing })];
  const door = rung.resumes === "auto" ? DOORS[rung.reason ?? ""] : undefined;
  const attributes = door?.attributes(rung);
  if (door === undefined || attributes === undefined || !rights.holds(door.right)) return undefined;
  return { label: i18next.t(door.label), attributes, ...readUnless(rights, door.settles) };
}

/**
 * What a rung waiting on a disk says: the disk by its name, what is wrong with it, then what lifts it.
 *
 * @param disk The disk, or several separated by a comma.
 * @param state What is wrong with it.
 * @returns The two sentences.
 */
function diskSentence(disk: string, state: NonNullable<Rung["diskState"]>): string {
  const names = disk.split(",").map((name) => name.trim());
  const values = {
    disk: new Intl.ListFormat(i18next.language, { type: "conjunction" }).format(names),
    count: names.length,
  };
  return `${i18next.t(`surfaces.ladder.diskReasons.${state}`, values)} ${i18next.t(`surfaces.ladder.diskLifts.${state}`, values)}`;
}

/**
 * What a stopped rung says (Q7, « chaque carte dit sa cause, ce qui la lève »):
 * its cause, then — for a block the ENGINE lifts on its own — what lifts it.
 *
 * @param rung The rung the card stands on, its reason set.
 * @returns The sentence, or the two.
 */
export function causeSentence(rung: Rung): string {
  const reason = rung.reason ?? "";
  // A RATIO DEFERRAL NAMING NO FLOOR OR NO TRACKER says the torrent's own ratio is under the filing floor, with no
  // name and no figure (row 821): the ingest may read a floor no tracker carries, and an empty placeholder is no word.
  const unset = reason === RATIO_DEFERRAL && (rung.minimumRatio == null || rung.tracker == null);
  const trackers = trackersOf(rung);
  const values = {
    tracker: new Intl.ListFormat(i18next.language, { type: "conjunction" }).format(trackers.map(trackerName)),
    // THE VERB AGREES WITH THE TRACKERS NAMED: « c411 ne répond pas », « c411 et v3x ne répondent pas ».
    count: Math.max(1, trackers.length),
    provider: rung.provider ?? "",
    size: rung.size == null ? "" : sizeOf(rung.size),
    minimum: new Intl.NumberFormat(i18next.language).format(rung.minimumRatio ?? 0),
    ratio: new Intl.NumberFormat(i18next.language, { maximumFractionDigits: 2 }).format(rung.ratio ?? 0),
  };
  // THE TWO FIGURES OF A DEFERRAL UNDER THE GLOBAL FLOOR, when the server serves both (row 849): the ratio read
  // and the floor it is under. No tracker is named: none carries that floor.
  const figured = unset && rung.minimumRatio != null && rung.ratio != null;
  // NO FLOOR SERVED is never an invented « 0 ».
  // A SEARCH A TRACKER'S OUTAGE HOLDS says the search waits, not a torrent (ruling A of 2026-12-10).
  const searched = rung.rung === SEARCHED_RUNG && i18next.exists(`surfaces.ladder.searchReasons.${reason}`, values);
  const cause = unset
    ? i18next.t(figured ? "surfaces.ladder.ratioUnderFilingFloor" : "surfaces.ladder.ratioWithoutThreshold", values)
    : i18next.t(searched ? `surfaces.ladder.searchReasons.${reason}` : `surfaces.ladder.reasons.${reason}`, values);
  if (rung.resumes !== "auto") return cause;
  if (rung.clientRefusal != null) return i18next.t(`surfaces.ladder.clientRefusals.${rung.clientRefusal}`);
  if (rung.disk != null && rung.diskState != null) return diskSentence(rung.disk, rung.diskState);
  const liftUnset = figured ? "surfaces.ladder.liftAtFilingFloor" : "surfaces.ladder.liftWithoutThreshold";
  const resume = unset ? liftUnset : `surfaces.ladder.lifts.${reason}`;
  return i18next.exists(resume, values) ? `${cause} ${i18next.t(resume, values)}` : cause;
}

/**
 * What a rung that waits by itself says on one line of a card whose list is read while it moves; its journey says it whole.
 *
 * @param rung The rung the card stands on, its reason set.
 * @returns The line, or the whole sentence of a reason that asks something of a person.
 */
function causeLine(rung: Rung): string {
  const trackers = trackersOf(rung);
  const key = `surfaces.ladder.cardReasons.${rung.reason ?? ""}`;
  const values = { tracker: trackers.map(trackerName).join(", "), count: Math.max(1, trackers.length) };
  return i18next.exists(key, values) ? i18next.t(key, values) : causeSentence(rung);
}

/**
 * The day a rung was set aside, as the sentence says it.
 *
 * @param at When, epoch seconds, if the rung carries it.
 * @returns The day, or nothing when no time was recorded.
 */
function dayAside(at: number | null | undefined): string {
  return at == null ? "" : dayOf(at);
}

/**
 * What a row whose search found nothing says: the verdict, and when ITS OWN cadence searches again — the
 * row's date, never the job's next fire (row 585, I-02, I-08).
 *
 * @param nextAt When the row's next search is due, epoch seconds, if the answer carries it.
 * @param filtered Releases exist and his profile rejects them all: the verdict says that, never « rien trouvé ».
 * @param refusals What its search refused, where the server says it.
 * @param steady Whether it must hold on one line: a bare « rien trouvé » is then its chip's to say.
 * @returns The sentence.
 */
function searchVerdict(
  nextAt: number | null | undefined, filtered = false, refusals?: Schemas["SearchRefusals"], steady = false,
): string {
  // THE ROW'S OWN CAUSE, where its search names one (row 886): « 3 trouvées, aucune en français », never the
  // one sentence every refused request shared.
  const cause = refusals === undefined || refusals.rawCount === 0 ? null : refusalVerdict(refusals, i18next.t);
  const verdict = cause !== null ? "searchRefused" : filtered ? "searchFiltered"
    : steady && nextAt != null ? "searchNext" : "searchVerdict";
  const words = cause === null ? {} : { verdict: cause };
  if (nextAt == null) return i18next.t(`surfaces.card.${verdict}Bare`, words);
  if (nextAt * 1000 <= Date.now()) return i18next.t(`surfaces.card.${verdict}Due`, words);
  // ON THE VERY DAY, THE HOUR: « le 28 décembre » read on the 28th said nothing the panel's « à 15 h 40 » did not.
  if (isToday(nextAt)) return i18next.t(`surfaces.card.${verdict}Today`, { ...words, time: timeOfDay(nextAt) });
  return i18next.t(`surfaces.card.${verdict}`, { ...words, day: dayOf(nextAt) });
}

/**
 * A card as its tab draws it, told whether any search is scheduled.
 *
 * @param card The card, as the queue serves it.
 * @param nextSearch The scheduler's next fire: null when the environment schedules none, undefined while unread.
 * @returns The card, marked when no search is scheduled; the same card otherwise.
 */
export function onSchedule<Card extends MediumCard>(card: Card, nextSearch: string | null | undefined): Card {
  return nextSearch === null ? { ...card, searchStopped: true } : card;
}

/**
 * The current rung's chip, in words: its name — or, on a Plex check waiting on his answer, that it
 * waits for him, or that Plex found nothing there is no match to confirm.
 *
 * A DOWNLOAD THE TRIAGE LEAVES ALONE says the triage's reason, in the words its panel uses: « copie dans la
 * zone de tri » named a step under way on a card whose sentence says it will not be filed.
 *
 * @param name The rung's name.
 * @param reason The rung's reason, if any.
 * @param match The card's Plex match, if it carries one.
 * @returns The chip's words.
 */
function chipLabel(name: string, reason: string | undefined, match: MediumCard["plexMatch"]): string {
  if (reason !== undefined && TRIAGE_REASONS.has(reason)) return i18next.t(`surfaces.ladder.causeShort.${reason}`);
  if (reason !== TO_CONFIRM) return name;
  return plexChip(match, name);
}

/**
 * What a card says of a dead download whose replacement the reswitch holds back — since when; the cause is its
 * journey's to say (row 954).
 *
 * @param rung The rung the card stands on.
 * @param steady Whether it must hold on one line.
 * @returns The sentence, or undefined where nothing is held back.
 */
function withheldLine(rung: Rung, steady: boolean): string | undefined {
  return rung.replacementWithheld ? withheldSince(rung.replacementWithheld, dayAside, steady) : undefined;
}

/**
 * What a card says of the rung that runs: the copy it makes, its download and why it does not move, or the replacement
 * of its dead download held back.
 *
 * @param rung The rung the card stands on.
 * @param steady Whether it must hold on one line.
 * @returns The sentence, or undefined where the rung says nothing more.
 */
function runningLine(rung: Rung, steady: boolean): string | undefined {
  if (rung.filing !== undefined) return steady ? filingCardLine(rung.filing) : filingLine(rung.filing);
  const withheld = withheldLine(rung, steady);
  if (rung.download == null) return withheld;
  // ONE LINE ALONE: a silent client first, what it last gave may be true no more; then what holds the replacement back.
  if (steady) return rung.download.knownAt == null && withheld !== undefined ? withheld : downloadCardLine(rung.download);
  const said = downloadSentences(rung.download, withheld !== undefined);
  return [...said, ...(withheld === undefined ? [] : [withheld])].join(" ") || undefined;
}

/**
 * The share of the rung's own work that is done, for its bar: the copy's, or the download's.
 *
 * @param rung The rung the card stands on.
 * @returns The share, or undefined where the rung has none to say.
 */
function runningShare(rung: Rung) {
  if (rung.filing !== undefined) return filingShare(rung.filing);
  return rung.download == null ? undefined : downloadShare(rung.download);
}

/**
 * A card's ladder, as its strip, its figure, its chip and the sentence its rung knows.
 *
 * @param ladder The medium's rungs.
 * @param match The card's Plex match, if it carries one.
 * @param searchNothing The chip's word where its last search concluded with nothing to take, else null.
 * @param steady Whether its sentence must hold on one line.
 * @returns What the card draws of it.
 */
function ladderMarkup(ladder: Rung[], match: MediumCard["plexMatch"], searchNothing: string | null, steady: boolean) {
  const current = currentRung(ladder, { foundNothing: searchNothing !== null });
  const strip: StripCell[] = ladder.map((rung) => ({ state: asksSomebody(rung) ? "asks" : rung.state }));
  const reason = ladder[current].reason;
  const setAside = ladder[current].state === "aside";
  // THE RUNG'S TENSE FOLLOWS ITS STATE (operator, 2026-12-12, ruling A, both parts): a rung that is not
  // done — to run, running, waiting, blocked or set aside — is named in its in-progress form (« copie dans
  // la zone de tri », « identification »), a finished one in its done form (« copié dans la zone de tri »).
  // The journey sheet keeps the done-form list: it names every rung, whichever its state.
  const name = rungName(ladder[current].rung, ladder[current].state);
  return {
    strip,
    // WHO SET IT ASIDE, AND WHEN, composed from the date the rung carries —
    // never a constant (§13). It outranks the row's own reason: the folder is
    // waiting for him now, not for the step that stopped it.
    setAside: setAside ? i18next.t("surfaces.ladder.setAside", { day: dayAside(ladder[current].at) }) : undefined,
    // THE REASON THE LADDER KNOWS, said in words, for a card whose row carries none
    // — a ratio deferral naming its tracker and THAT tracker's own threshold.
    // A TRACKER WITH NO THRESHOLD OF ITS OWN is said to have none — never an
    // invented « 0 ».
    reason: reason === undefined ? runningLine(ladder[current], steady)
      : steady ? causeLine(ladder[current]) : causeSentence(ladder[current]),
    progress: runningShare(ladder[current]),
    fraction: i18next.t("surfaces.ladder.figure", { position: current + 1, count: ladder.length }),
    chip: {
      tone: reason === TO_CONFIRM ? AWAITING_ANSWER_TONE : searchNothing !== null ? RUNG_TONE.pending : RUNG_TONE[ladder[current].state],
      // A SEARCH THAT FOUND NOTHING says so, not the rung it has not reached (row 585, I-01).
      label: searchNothing ?? (ladder[current].download == null
        ? chipLabel(name, reason, match) : downloadStep(ladder[current].download, name)),
    },
  };
}

// How a card several accounts asked for says it, where the answer names no single asking: they
// asked for it, and « demandé par » is all that is true of them.
const ASKED = "asked";

// What the answer's own `via` on each requester is read against.
const KNOWN_VIA = new Set(["follow", "followRemoved", "qbittorrent", "request", "requestRemoved"]);

/**
 * The line saying where an acquisition came from — ONE composition, read by its
 * card and by its panel, which carries it whole where the card truncates it.
 *
 * FROM THE ANSWER: its requesters' names and where each one asked. An
 * acquisition whose origin is not known says so, never nothing; a folder
 * dropped by hand asked nobody, and its subtitle already says it was.
 *
 * EACH REQUESTER IS WORDED BY ITS OWN `via` (row 586): a series one account
 * requested once and another follows says « demandé par A, pour cette saison »
 * and « suivi par B », never the first asker's wording over both. A follow is
 * never worded as a request.
 *
 * @param medium The card's row.
 * @param ofShow Whether the line is the show's, over several of its seasons: it names none of them.
 * @returns The line, or undefined where the card draws none.
 */
export function originLine(
  medium: Pick<MediumCard, "requester" | "requesters" | "ladder" | "droppedByHand" | "season">,
  ofShow = false,
): string | undefined {
  // A request of a known season says which; every other wording is the same line for every row.
  const worded = (via: string, name: string | undefined) =>
    via === "request" && ofShow ? i18next.t("surfaces.card.requester.asked", { name })
      : via === "request" && medium.season != null
      ? i18next.t("surfaces.card.requester.requestOfSeason", { name, season: medium.season })
      : i18next.t(`surfaces.card.requester.${via}`, { name });
  const names = (list: readonly { name: string; removed?: boolean }[]) =>
    new Intl.ListFormat(i18next.language, { type: "conjunction" }).format(list.map(requesterName));
  const requesters = medium.requesters ?? [];
  // THE REQUESTERS ARE WHO ASKED, each saying where: one segment per `via`, in the order
  // the answer lists them, joined by a middle dot (the line already uses it as its separator).
  if (requesters.length > 0 && requesters.every((one) => one.via !== undefined && KNOWN_VIA.has(one.via))) {
    const order = [...new Set(requesters.map((one) => one.via as string))];
    return order.map((via) => worded(via, names(requesters.filter((one) => one.via === via)))).join(" · ");
  }
  // THE ANSWER NAMES NO `via` PER REQUESTER: the first asker's, as the card's `requester` says it.
  // PLURAL WHERE SEVERAL ASKED (round 9 Q16): « demandé par camille et Léa ». The names are
  // joined by the language's own list, never by a typed conjunction. They are who asked
  // whenever the answer carries them: a card reassigned to one other account names that
  // account, never the name the row's origin was first recorded under (the reader's L18 round).
  const asked = requesters.length > 0 ? names(requesters) : medium.requester?.name;
  const via = medium.requester?.via ?? (requesters.length > 1 ? ASKED : undefined);
  if (via)
    return worded(via, asked);
  return medium.ladder && !medium.droppedByHand ? i18next.t("surfaces.card.requester.unknown") : undefined;
}

/**
 * The address of a card's panel, by the id the card serves (served-state P2, DESIGN § 3.2).
 *
 * Its tunnel's when one carries it, else its wanted row's, else its medium's identity (a follow, a direct add no
 * tunnel carries yet). Only a card that serves none of the three is named by its title.
 *
 * @param medium The card.
 * @returns `journey:<journeyId>`, `acquisition:<acquisitionId>`, `media:<kind>:<provider>:<id>` or `media:<title>`.
 */
export function cardPanelAddress(
  medium: Pick<MediumCard, "title" | "journeyId" | "acquisitionId" | "ids" | "k" | "kind">,
): string {
  if (medium.journeyId != null) return `journey:${medium.journeyId}`;
  if (medium.acquisitionId != null) return `acquisition:${medium.acquisitionId}`;
  return mediumAddress(medium.title, { ids: medium.ids, kind: medium.k ?? medium.kind });
}

/**
 * The address a card's body opens: its own panel for a medium, its folder's for a folder with no sheet.
 *
 * @param medium The medium, as the list holds it.
 * @returns The body's `data-panel`.
 */
function cardBodyAddress(medium: Pick<MediumCard, "title" | "journeyId" | "acquisitionId" | "mediaId" | "ids" | "k" | "kind" | "panel">): string {
  const cardAddress = cardPanelAddress(medium);
  // A FOLDER'S PANEL IS ADDRESSED BY ITS STAGED MEDIUM (served-state P2); one not staged yet, by its card.
  // french-ok: a panel ADDRESS kind, a contract value the delegation and R46 read
  const folderAddress = medium.mediaId != null ? `dossier:${medium.mediaId}` : cardAddress;
  return medium.panel || (medium.ids != null ? cardAddress : folderAddress);
}

/**
 * What a card stopped on a failed step says: the step, and the step's own reason where it said one.
 *
 * THE CARD SAYS THE STEP AND A SHORT CAUSE, NEVER A WHOLE SENTENCE (row 949), but for a name another library folder
 * bears: the folder to settle is what the person needs, and no short form names it. The short cause comes from the `reasons`
 * catalogue by the reason's code, never from a list of codes here. A reason the catalogue holds no short form for (or
 * none served) leaves the step's own sentence alone: the whole sentence with its way out is said on the panels the card
 * opens and on the run page, where the room is.
 *
 * @param step The pipeline step that failed.
 * @param reason The step's own reason, if it served one.
 * @returns The sentence.
 */
function failedStepSaid(step: string, reason: Schemas["StepReason"] | null | undefined): string {
  if (reason && (namesFolderTaken(reason) || namesArchives(reason))) return reasonInWords(reason);
  const named = i18next.t(`screens.run.step.${step}`);
  const short = reason ? shortReasonInWords(reason) : null;
  if (short !== null) return i18next.t("surfaces.card.failedStepShort", { step: named, reason: short });
  return i18next.t("surfaces.card.failedStep", { step: named });
}

/**
 * What tells the medium Plex matched from the one held: its title, else its year, else its number.
 *
 * « RECONNU COMME « REBELLE », PAS COMME CE TITRE » on the card of « Rebelle » said nothing: two films bear it.
 *
 * @param match The match.
 * @param title The title the card says.
 * @returns The sentence.
 */
function otherMediumSaid(match: NonNullable<MediumCard["plexMatch"]>, title: string): string {
  if (!readsAlike(match.title, title))
    return i18next.t("surfaces.card.plexMatch", { title: match.title });
  if (match.year !== undefined && match.heldYear !== undefined && match.year !== match.heldYear)
    return i18next.t("surfaces.card.plexMatchYear", { medium: mediumNamed(match, [{ title, year: match.heldYear }]), held: match.heldYear });
  const [matched, held] = [match.ids ?? {}, match.heldIds ?? {}] as Record<string, unknown>[];
  const provider = Object.keys(held).find((name) => held[name] != null && matched[name] != null);
  if (provider === undefined) return i18next.t("surfaces.card.plexMatchOther");
  return i18next.t("surfaces.card.plexMatchNumber",
    { title: match.title, number: numberSaid(provider, matched[provider]), held: numberSaid(provider, held[provider]) });
}

/**
 * What a card waiting on Plex's match says of it.
 *
 * @param match The match.
 * @param title The title the card says.
 * @returns The sentence.
 */
function plexSaid(match: NonNullable<MediumCard["plexMatch"]>, title: string): string {
  const sentence = plexUnrecognised(match) ? "surfaces.card.plexUnrecognised"
    : plexNoSection(match) ? "surfaces.card.plexNoSection"
    : plexFoundNothing(match) ? "surfaces.card.plexNotFound"
    : plexTitleSuspect(match) ? "surfaces.card.plexTitleSuspect" : undefined;
  return sentence === undefined ? otherMediumSaid(match, title) : i18next.t(sentence, { title: match.title });
}

/**
 * What a card says of its Plex check under way: since when, and when its answer comes at the latest.
 *
 * @param check The check, where the card serves one.
 * @param steady Whether it must hold on one line: until when, or since when it waits its turn.
 * @returns The sentence.
 */
export function plexCheckSaid(check: Schemas["PlexCheck"] | undefined, steady = false): string {
  if (steady) {
    if (check === undefined) return i18next.t("surfaces.card.plexShort");
    return check.until === undefined
      ? i18next.t("surfaces.card.plexShortWaits", { since: timeOfDay(check.since) })
      : i18next.t("surfaces.card.plexShortUntil", { until: timeOfDay(check.until) });
  }
  if (check === undefined) return i18next.t("surfaces.card.plexChecking");
  const since = timeOfDay(check.since);
  return check.until === undefined
    ? i18next.t("surfaces.card.plexCheckingWaits", { since })
    : i18next.t("surfaces.card.plexCheckingUntil", { since, until: timeOfDay(check.until) });
}

/**
 * Why a card stopped where it stands, in its own words.
 *
 * @param card The card.
 * @param rung The rung it is stopped on.
 * @returns The sentence.
 */
export function stopSaid(card: Schemas["QueueCard"], rung: Rung): string {
  if (card.plexMatch) return plexSaid(card.plexMatch, card.title);
  return card.failedStep ? failedStepSaid(card.failedStep, card.failedReason) : causeSentence(rung);
}

/**
 * A card's reason line, led by what was asked for when the medium was identified as another.
 *
 * IT ADDS TO THE REASON, never replaces it: a stop still says its cause. WHAT ITS FILES REALLY HOLD comes last.
 *
 * @param medium The medium.
 * @param reason The card's reason, as markup.
 * @returns The line, as markup.
 */
function afterNotAsked(medium: MediumCard, reason: string | undefined): string | undefined {
  const notAsked = notAskedSaid(medium.k ?? medium.kind, medium.askedFor);
  // WHAT ITS FILES REALLY HOLD follows the reason: a language nothing says, a frame smaller than announced.
  const tracks = tracksSaid(medium.tracksRead, asksAudio(medium.failedReason));
  // A SHORT REASON ENDS WITHOUT A STOP: one is put where a sentence follows it.
  if (tracks !== null && reason !== undefined && !/[.?!]$/.test(reason.replace(/<[^>]*>/g, ""))) reason += ".";
  const whole = wholeSeasonSaid(medium);
  const said = [notAsked === null ? "" : escapeMarkup(notAsked), whole === null ? "" : escapeMarkup(whole), reason,
    tracks === null ? "" : escapeMarkup(tracks)];
  return said.filter(Boolean).join(" ") || undefined;
}

/**
 * A card's reason line, followed by what its medium lacks once scraped.
 *
 * A CARD THAT STOPPED, CLOSED OR WAITS FOR AN ANSWER SAYS THAT ALONE: its journey says the rest.
 *
 * @param medium The medium.
 * @param reason The card's reason, as markup.
 * @returns The line, as markup.
 */
function beforeLacks(medium: MediumCard, reason: string | undefined): string | undefined {
  if (medium.closure || medium.plexMatch || medium.failedReason != null || medium.failedStep) return reason;
  const filed = medium.ladder?.some((rung) => rung.rung === "shelved" && rung.state === "done") === true;
  return [reason, ...lacksSentences(medium.lacks, filed).map(escapeMarkup)].filter(Boolean).join(" ") || undefined;
}

/**
 * A card's reason line, followed by what its scrape left for a person: a subtitle whose video cannot be told.
 *
 * IT ADDS TO THE REASON, never replaces it, and says it in few words: the journey's sheet names the files.
 *
 * @param medium The medium.
 * @param reason The card's reason, as markup.
 * @returns The line, as markup.
 */
function withRemarks(medium: MediumCard, reason: string | undefined): string | undefined {
  if (medium.closure || !medium.remarks?.length) return reason;
  const said = [...new Set(medium.remarks.map((one) => shortReasonInWords(one) ?? reasonInWords(one)))].join(", ");
  return [reason, escapeMarkup(i18next.t("surfaces.card.remarks", { said }))].filter(Boolean).join(" ");
}

/**
 * A card's ladder, drawn, or null for a card that has none.
 *
 * @param medium The medium.
 * @param steady Whether its sentence must hold on one line.
 * @returns What the card draws of it.
 */
function ladderDrawn(medium: MediumCard, steady = false) {
  return medium.ladder ? ladderMarkup(medium.ladder, medium.plexMatch,
    medium.foundNothing === true ? nothingToTakeWord(medium, i18next.t) : null, steady) : null;
}

/**
 * What a card says of where it stands, in plain words.
 *
 * @param medium The medium.
 * @param onLadder Its ladder, drawn.
 * @param steady Whether what runs by itself must hold on one line.
 * @returns The sentence, or undefined for a card that has nothing to say beside its step.
 */
function sentenceOf(medium: MediumCard, onLadder: ReturnType<typeof ladderDrawn>, steady = false): string | undefined {
  if (medium.closure) return closureWords(medium.closure);
  if (medium.plexMatch) return plexSaid(medium.plexMatch, medium.title);
  // ANOTHER FILM WAS TAKEN: « Téléchargé » under the asked title said it was that one.
  if (medium.takenInstead) return i18next.t("surfaces.card.takenInstead", { taken: medium.takenInstead });
  if (onLadder?.setAside) return onLadder.setAside;
  // A STEP THAT FAILED says which step (B-671): a card of « À traiter » always
  // says its cause, never nothing — and the step outranks the bare token
  // `step_error` its rung carries (K4b-G8).
  // STOPPED ON PURPOSE IS NO FAILURE: it says so, and by whom.
  if (medium.failedReason != null && isStop(medium.failedReason)) return stopInWords(medium.failedReason, medium.failedStep);
  if (medium.failedStep) return failedStepSaid(medium.failedStep, medium.failedReason);
  // THE RELEASE HE PICKED WAS NOT TAKEN, AND WHY: the limit, on the card, never in the log alone.
  if (medium.pickHeld) return heldPickSentence(medium.pickHeld, i18next.t) ?? "";
  if (onLadder?.reason) return onLadder.reason;
  // FILED, AND PLEX HAS NOT AGREED YET: the card stays on « En cours » and says what it waits on.
  if (medium.ladder && plexCheckOwed(medium)) return plexCheckSaid(medium.plexCheck, steady);
  // A REFUSED IDENTIFIER IS THE BLOCK'S CAUSE ([888]): the card stood in « À traiter » with no word.
  if (medium.trackerKeyRefused === true) return i18next.t("surfaces.card.trackerKeyRefused");
  // FOUND AND NOT TAKEN, or taken and lost: what stopped it, until a search says its own verdict.
  if (medium.grabFailed) return grabFailedSentence(medium.grabFailed, i18next.t) ?? "";
  // A FILM THAT IS NOT OUT YET (row 813): the date and that no search runs before it, never « rien trouvé »
  // for a film no tracker can hold.
  if (medium.releaseDate)
    return i18next.t("surfaces.card.awaitedRelease", { date: dateLabel(medium.releaseDate) ?? medium.releaseDate });
  if (medium.releaseUndated && !medium.foundNothing) return awaitedUndatedSentence(medium);
  // NO NEXT SEARCH IS PROMISED WHERE NONE IS SCHEDULED: the row's due date is only when the pass
  // would take it, and « à la prochaine passe » beside « Recherche automatique : arrêtée » was a lie.
  // NO PACK, EPISODES TO BE HAD: what is offered, and when it goes by episodes without the gesture.
  const alone = medium.searchRefusals?.episodesAlone;
  if (alone !== undefined)
    return `${episodesAloneSaid(alone, i18next.t)}. ${episodesAloneWaitSaid(alone, i18next.t)}`;
  return medium.foundNothing
    ? searchVerdict(medium.searchStopped === true ? null : medium.nextSearchAt, medium.allFiltered === true, medium.searchRefusals, steady)
    : undefined;
}

/**
 * The state chip a card wears.
 *
 * A FILM NOT RELEASED YET HAS NOT STARTED: « recherche sur les trackers · 2 sur 8 » said a search under way over a
 * film no tracker can hold. Its chip says it is not out, its sentence the date, and no ladder is drawn.
 *
 * @param medium The medium.
 * @param onLadder Its ladder, drawn.
 * @returns The chip, or null for a card in no state.
 */
function chipOf(medium: MediumCard, onLadder: ReturnType<typeof ladderDrawn>): { tone: string; label: string } | null {
  // « CLOS », in the neutral tone: nothing runs, nothing waits on him.
  if (medium.closure) return { tone: CLOSED_TONE, label: i18next.t("surfaces.ladder.closed") };
  if (awaitsRelease(medium)) return { tone: UPCOMING_TONE, label: i18next.t("surfaces.ladder.notReleased") };
  if (onLadder) return onLadder.chip;
  return medium.chip ? { tone: medium.chip.tone, label: medium.chip.text } : null;
}

/** Where an acquisition stands, in its card's own words. */
export type CardStanding = { state: string | null; figure: string | undefined; sentence: string | undefined };

/**
 * Where a card stands, for a surface that lists it without drawing it: the very words its card says.
 *
 * @param medium The medium.
 * @returns Its chip's words, its figure where its ladder still counts, and its sentence.
 */
export function cardStanding(medium: MediumCard): CardStanding {
  const onLadder = ladderDrawn(medium);
  return {
    state: chipOf(medium, onLadder)?.label ?? null,
    figure: medium.closure || awaitsRelease(medium) ? undefined : onLadder?.fraction,
    sentence: sentenceOf(medium, onLadder),
  };
}

/**
 * What a card's strip leads to: the journey of the very acquisition it draws, never another season's.
 *
 * @param medium The medium.
 * @param item The season, the episode or the folder the card is named by.
 * @param step What its chip says.
 * @param figure Its step's figure.
 * @returns The act, or undefined for a card no journey is served for yet.
 */
function stripAct(medium: MediumCard, item: string | undefined, step: string | undefined, figure: string | undefined) {
  const journey = ladderIdOf({ journeyId: medium.journeyId ?? null, acquisitionId: medium.acquisitionId ?? null });
  if (journey === null) return undefined;
  const named = [medium.title, item].filter(Boolean).join(" ");
  return {
    label: i18next.t("surfaces.card.journeyOf", { named, where: [step, figure].filter(Boolean).join(", ") }),
    icon: icons.right,
    attributes: { "data-journey": journey },
  };
}

/**
 * One medium's card.
 *
 * TWO DIFFERENT ABSENCES, never merged: `withoutPoster` says there is no artwork, a
 * missing identity says there is no medium — a list item carries provider ids
 * exactly when a sheet stands behind its title. A card with no artwork still has a
 * sheet, and still leads to it.
 *
 * @param medium The medium, as the list holds it.
 * @param foot The section's action, if it offers one.
 * @param steady Whether the card keeps one height at every step, for a list read while its cards move.
 * @returns The card's markup.
 */
export function mediumCardMarkup(medium: MediumCard, foot?: MediumCardFoot | MediumCardFoot[], steady = false): string {
  const title = medium.title;
  // A SHEET STANDS BEHIND A PROVIDER THE MEDIUM IS ADDRESSED BY, never behind its title.
  const hasSheet = providerAddress(medium.ids, medium.k ?? medium.kind) !== null;
  const artworkMarkup = medium.withoutPoster
    ? `<span class="${posterFallback()}" data-part="card/poster-fallback"><b>${escapeMarkup(initials(title))}</b></span>`
    : posterArtworkMarkup(posterArtwork(icons, medium.poster, title, medium.k));
  const onLadder = ladderDrawn(medium, steady);
  const chip = chipOf(medium, onLadder);
  const sentence = sentenceOf(medium, onLadder, steady);
  const awaited = awaitsRelease(medium);
  const footOptions = foot === undefined ? [] : Array.isArray(foot) ? foot : [foot];
  // THE SEASON NAMES THE CARD where no line is served: v1 sends the season and the episode, never
  // the maquette's pre-formatted line (D-L08-5), and a show's seasons all read the same title.
  // ITS OWN JOURNEY'S, NEVER ITS NEIGHBOUR'S: a season's card in a folder two seasons share named both (2026-12-30). All
  // the folder holds is said by its panel, beside the acts that reach it, and names a card with no season of its own.
  // BUT ONE CARD THAT STANDS FOR BOTH NAMES BOTH, waiting or set aside: the other was named nowhere (2026-12-31).
  const line = standsFor(medium) ?? medium.secondaryLine ?? seasonCode(medium) ?? medium.folderHolds?.join(", ");
  return cardMarkup({
    title,
    // french-ok: the non-medium marker R46 reads, a contract value
    // THE ACQUISITION IT STANDS FOR, the id a landing names it by (DESIGN
    // maquette-season-recovery § 1.4: « Voir la carte de la saison »).
    attributes: {
      ...(medium.acquisitionId == null ? {} : { "data-acquisition": medium.acquisitionId }),
      ...(hasSheet ? {} : { "data-nonmedia": "dossier" }),
    },
    side: hasSheet
      ? {
          poster: artworkMarkup,
          attributes: {
            "aria-label": i18next.t("surfaces.card.sheetOf", { title }),
            "data-mediasheet": title,
            ...sheetLinkAttributes(medium.ids, medium.k ?? medium.kind),
          },
        }
      : {
          folderIcon: icons.folder,
          folderLabel: i18next.t("surfaces.card.folder"),
          attributes: {
            "aria-label": i18next.t("surfaces.card.folderActions", { title }),
            // A CARD WITH NO SHEET: its body's own address, its folder's (`cardBodyAddress`).
            "data-panel": cardBodyAddress(medium),
          },
        },
    // THE CARD'S PANEL is addressed by the id the card serves, never its title: two cards of one
    // title (two episodes, two shows of one name, a closed tunnel beside a fresh one) each open
    // their own (served-state P2).
    body: { "data-panel": cardBodyAddress(medium) },
    // WHO STARTED IT IS NOT DRAWN (operator, 2026-12-23, answer A of row 867: « plus de « auto » sur
    // les cartes »): an automatic acquisition's subtitle is its line, as a manual one's; the card
    // keeps « demandé par … ». The served `trigger` stays a fact the card does not say.
    subtitle: line,
    // A CLOSED TUNNEL SAYS WHY, once (Q8, Q9): it outranks what its ladder
    // said when it was still running.
    reason: beforeLacks(medium, withRemarks(medium, afterNotAsked(medium, medium.closure
      ? closureMarkup(medium.closure)
      // THE LINE ITS TAB WROTE, over everything but a stop only a person answers.
      : medium.reason && !medium.plexMatch && !medium.takenInstead && !onLadder?.setAside
      ? richTextMarkup(medium.reason)
      : sentence === undefined ? undefined : escapeMarkup(sentence)))),
    overview: medium.overview,
    // A CLOSED TUNNEL DRAWS NO LADDER POSITION (row 869): « 5 sur 8 » and a red stopped cell beside « clos » read
    // as a failure still running. It reads « clos » and its closure's sentence; the ladder stays in its journey.
    fraction: medium.closure || awaited ? undefined : onLadder ? onLadder.fraction : medium.f,
    chip,
    rating: medium.note != null ? String(medium.note) : undefined,
    // THE VOSTFR EXCEPTION IS SAID ON ITS CARD: every other acquisition is French only.
    caption: [medium.caption, medium.subtitlesAccepted === true ? i18next.t("surfaces.card.subtitlesAccepted") : null]
      .filter(Boolean).join(" · ") || undefined,
    fresh: medium.fresh ? i18next.t("surfaces.card.freshTag") : undefined,
    // THE LINE IS COMPOSED FROM THE ANSWER — its name and where the asking
    // happened — never from a constant (§13).
    requester: originLine(medium),
    // THE LADDER IS THE ONE STRIP: the card carries no five positions of its own (K4b-G2).
    strip: medium.closure || awaited ? undefined : onLadder?.strip,
    // THE STRIP OPENS ITS OWN CARD'S JOURNEY (operator, 2026-12-30): one card a season, one journey a card.
    stripAct: medium.closure || awaited || !onLadder ? undefined : stripAct(medium, line, chip?.label, onLadder.fraction),
    // HOW MUCH OF THE COPY IS DONE, under the sentence that says it.
    progress: medium.closure || awaited ? undefined : onLadder?.progress,
    foot: footOptions.length === 0
      ? undefined
      : footOptions.map((one: MediumCardFoot) => ({ label: one.label, solid: one.solid, attributes: one.attributes ?? {} })),
     steady,
     footRow: footRow(),
     originRow: originRow({ steady }),
  });
}

// What a tracker's card is marked by, among the cards that are no medium (R46).
const NON_MEDIUM_TRACKER = "tracker";
// The tone of an outage's chip: the engine lifts it on its own, so it WAITS (DECIDED 3).
const OUTAGE_TONE = RUNG_TONE.waiting;

/**
 * An outage's foot: the door to its tracker, drawn when the account may open the Trackers page (§ 17).
 *
 * @param outage The outage.
 * @param rights What the account may do.
 * @returns The door, or none.
 */
export function outageFoot(outage: TrackerOutage, rights: Rights): DoorFoot | undefined {
  if (!rights.holds(TRACKER_DOOR.right)) return undefined;
  return {
    label: i18next.t(TRACKER_DOOR.label),
    attributes: { "data-go": TRACKERS_PAGE, "data-dial": `${TRACKERS_TAB}${DIAL_SEPARATOR}${outage.tracker}` },
    ...readUnless(rights, TRACKER_DOOR.settles),
  };
}

/**
 * ONE CARD PER TRACKER THAT DOES NOT ANSWER (ruling A of 2026-12-10: « Une seule
 * carte pour la panne (« C411 injoignable — 9 recherches en attente »), avec sa
 * cause, où la régler, et la reprise automatique »). Its title names the
 * tracker, its subtitle the acquisitions it holds — searches and tunnels — its
 * reason line the cause and the lift; its foot ALONE leads where it is settled,
 * as every door of « À traiter » (R507) — drawn when the account may open the
 * Trackers page (§ 17).
 *
 * @param outage The outage, as the queue serves it.
 * @param rights What the account may do.
 * @returns The card's markup.
 */
export function outageCardMarkup(outage: TrackerOutage, rights: Rights): string {
  const foot = outageFoot(outage, rights);
  // THE TRACKER IS SAID AS THE INTERFACE NAMES IT (« C411 »), its key kept for where it leads.
  const name = trackerName(outage.tracker);
  const values = { tracker: name, count: outage.waiting };
  const cause = outage.since == null
    ? i18next.t("screens.acquisition.outage.cause", values)
    : i18next.t("screens.acquisition.outage.causeSince", { tracker: name, time: momentOf(outage.since) });
  return cardMarkup({
    title: i18next.t("screens.acquisition.outage.title", values),
    // NO MEDIUM, NO SHEET (R46): a tracker's card says it is not a medium, and its picture leads
    // nowhere — the tracker's icon over its name, as a decision's card draws its kind.
    attributes: { "data-outage": outage.tracker, "data-nonmedia": NON_MEDIUM_TRACKER },
    side: { picture: posterArtworkMarkup({ source: undefined, icon: icons.transfer, label: name }) },
    body: {},
    subtitle: i18next.t(outage.waiting === 0 ? "screens.acquisition.outage.none" : "screens.acquisition.outage.waiting",
      values),
    reason: escapeMarkup(`${cause} ${i18next.t("screens.acquisition.outage.lift", values)}`),
    chip: { tone: OUTAGE_TONE, label: i18next.t("surfaces.ladder.causeShort.tracker_unreachable") },
    foot: foot === undefined ? undefined : [foot],
  });
}

// What a lost seed's card is marked by, among the cards that are no medium (R46).
const NON_MEDIUM_TORRENT = "torrent";

/**
 * A lost seed's foot: its torrent's panel, where its removal stands.
 *
 * @param lost The torrent.
 * @param rights What the account may do.
 * @returns The door.
 */
export function lostSeedFoot(lost: LostSeed, rights: Rights): DoorFoot {
  return {
    label: i18next.t("screens.acquisition.lostSeed.door"),
    attributes: { "data-panel": `torrent:${lost.infoHash}:${lost.tracker}` },
    ...readUnless(rights, ["trackers.control"]),
  };
}

/**
 * ONE CARD PER TORRENT WHOSE FILES LEFT THE DISK while its seeding was owed: the client still holds it, sends
 * nothing, and its tracker counts the obligation broken. Its reason says the two ways out, his alone — put the
 * files back, or remove the torrent; its foot opens the torrent's panel, where both are read. FILES PUT BACK SEED
 * NOTHING until the client checks them: the card stays, and asks for that check. The server serves it only to an
 * account that sees the trackers.
 *
 * @param lost The torrent, as the queue serves it.
 * @param rights What the account may do.
 * @returns The card's markup.
 */
export function lostSeedCardMarkup(lost: LostSeed, rights: Rights): string {
  const name = trackerName(lost.tracker);
  const values = { tracker: name, time: momentOf(lost.since) };
  return cardMarkup({
    title: lost.title,
    attributes: { "data-lost-seed": lost.infoHash, "data-nonmedia": NON_MEDIUM_TORRENT },
    side: { picture: posterArtworkMarkup({ source: undefined, icon: icons.transfer, label: name }) },
    body: {},
    subtitle: i18next.t("screens.acquisition.lostSeed.subtitle", values),
    reason: escapeMarkup(lost.filesBack
      ? `${i18next.t("screens.acquisition.lostSeed.backCause", values)} ${i18next.t("screens.acquisition.lostSeed.backLift")}`
      : `${i18next.t("screens.acquisition.lostSeed.cause", values)} ${i18next.t("screens.acquisition.lostSeed.lift")}`),
    chip: lost.filesBack
      ? { tone: "warning", label: i18next.t("screens.acquisition.lostSeed.backChip") }
      : { tone: "danger", label: i18next.t("screens.acquisition.lostSeed.chip") },
    foot: [lostSeedFoot(lost, rights)],
  });
}

// What the trigger's hold is marked by, among the cards that are no medium (R46).
const NON_MEDIUM_TRIGGER = "trigger";
// Système's pipeline section, where a person turns the trigger back on.
const PIPELINE_SECTION = "pipeline";

/**
 * The trigger's hold's foot: Système's pipeline section, where a person turns it back on.
 *
 * @param hold The hold.
 * @param rights What the account may do.
 * @returns The door; none where the configuration turned it off, nor for an account that may not open Système.
 */
export function triggerHoldFoot(hold: TriggerHold, rights: Rights): DoorFoot | undefined {
  if (hold.reason !== "person") return undefined;
  const door = systemDoor("screens.acquisition.triggerHold.door", PIPELINE_SECTION, ["pipeline.control"]);
  if (!rights.holds(door.right)) return undefined;
  return {
    label: i18next.t(door.label), attributes: door.attributes({ rung: "", state: "waiting" }) ?? {},
    ...readUnless(rights, door.settles),
  };
}

/**
 * ONE CARD FOR THE AUTOMATIC TRIGGER'S HOLD (row 403; operator-method, « chaque carte dit sa
 * cause, ce qui la lève et où elle se règle »), as a tracker's outage is one (ruling A). Its title
 * names the trigger off, its subtitle the downloads it holds, its reason line the cause, where it
 * is turned back on and the auto-resume. Turned off by a person, its foot ALONE leads to Système's
 * pipeline section, drawn when the account may open Système (§ 17); off by the configuration, no
 * lever in the interface turns it on, so it offers no door.
 *
 * @param hold The hold.
 * @param rights What the account may do.
 * @returns The card's markup.
 */
export function triggerHoldCardMarkup(hold: TriggerHold, rights: Rights): string {
  const foot = triggerHoldFoot(hold, rights);
  // THE PICTURE NAMES IT SHORT: the title's long words would be cut at a poster's width.
  const picture = i18next.t("screens.acquisition.triggerHold.picture");
  return cardMarkup({
    title: i18next.t("screens.acquisition.triggerHold.title"),
    attributes: { "data-trigger-hold": hold.reason, "data-nonmedia": NON_MEDIUM_TRIGGER },
    side: { picture: posterArtworkMarkup({ source: undefined, icon: icons.pause, label: picture }) },
    body: {},
    subtitle: i18next.t("screens.acquisition.triggerHold.waiting", { count: hold.waiting }),
    reason: escapeMarkup(`${i18next.t(`screens.acquisition.triggerHold.cause.${hold.reason}`)} ${
      i18next.t(`screens.acquisition.triggerHold.lift.${hold.reason}`)}`),
    chip: { tone: RUNG_TONE.waiting, label: i18next.t("screens.acquisition.triggerHold.chip") },
    foot: foot === undefined ? undefined : [foot],
  });
}
