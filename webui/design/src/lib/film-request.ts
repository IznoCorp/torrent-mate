// THE LIVE ACQUISITION OF A FILM, read by the medium's key — what its sheet, its card in the « + » screen and that
// card's panel all say « en cours » from.
//
// A film added, then un-followed while its download runs, has no follow and is not in the library
// yet: its sheet read « Dans votre médiathèque non », « Suivi inactif », and offered « Ajouter »
// over the running acquisition. Its card is live in the queue, and it is the medium's by the
// interface's one rule (`same-medium.ts`), the test the season rows use (`askedSeasons`).
import i18next from "i18next";
import { awaitsRelease, inFlightCards, isBlock, leftByTheTriage, liveCards, stoppedCards } from "./arrival-slots";
import { dateLabel } from "./clock";
import { followsIt, type Shared } from "./co-followers";
import { currentRung } from "./current-rung";
import { nothingToTakeWord } from "./follow-outcome";
import type { ChipTone } from "../ui/variants";
import type { QueueCard } from "./engine-queue";
import type { AcquisitionQueue } from "./queue";
import type { Rights } from "./rights";
import { ofTheSameMedium, type Medium } from "./same-medium";

/**
 * The live card of a film: its acquisition, on its way or stopped for a hand.
 *
 * NEVER A SERIES' CARD. A series' folder card has no season either, a provider numbers films and
 * series apart (the same `tmdb` number names one of each): read without its kind, such a card made
 * the film's sheet say « en cours » and withdrew « Ajouter ». A card nothing says the kind of (a
 * folder no acquisition asked for) stays eligible.
 *
 * @param queue The queue as the server answered it.
 * @param medium The medium, as its sheet or its result says it.
 * @returns The card, or null when no acquisition of the medium is known to be live.
 */
export function liveCardOf(queue: AcquisitionQueue | undefined, medium: Medium): QueueCard | null {
  if (queue === undefined) return null;
  const films = liveCards(queue).filter((card) => card.kind !== "show" && card.season == null);
  return ofTheSameMedium(medium, films)[0] ?? null;
}

/**
 * Whether the account already asks the replacement of a film the library holds: a second ask would be refused.
 *
 * ANOTHER'S IS JOINED, never refused: the act stays offered to who does not ask it. One that only follows the film,
 * with no quality of its own and no right to delete the copy, asked no replacement either.
 *
 * @param follow The film's follow, if there is one.
 * @param rights What the account may do.
 * @param held The quality of the copy in place, where the surface knows it: one not above it asks nothing.
 * @returns True when it asks it.
 */
export function asksReplacement(
  follow: (Shared & { replacing?: boolean; ownQuality?: string | null }) | undefined, rights: Rights,
  held?: string | null,
): boolean {
  if (follow?.replacing !== true || !followsIt(follow, rights)) return false;
  return rights.holds("library.delete")
    || (follow.ownQuality != null && follow.ownQuality !== "any" && (held == null || parseInt(follow.ownQuality, 10) > parseInt(held, 10)));
}

/**
 * The card of a film the library holds already, while the last rung of what brought it is not passed.
 *
 * FILED IS NO LIVE ACQUISITION (`liveCards`), and it is not finished either: Plex still checks the copy and « En cours »
 * lists it. Its sheet leads to that card as a show's does, rather than offer to replace a copy that has just come. An
 * earlier rung is a replacement on its way, which another account may still join.
 *
 * @param queue The queue as the server answered it.
 * @param medium The medium, as its sheet says it.
 * @returns The card, or null where nothing filed is being checked.
 */
export function checkedCardOf(queue: AcquisitionQueue | undefined, medium: Medium): QueueCard | null {
  if (queue === undefined) return null;
  const checked = [...inFlightCards(queue), ...stoppedCards(queue)].filter((card) => {
    const ladder = card.ladder ?? [];
    return card.kind !== "show" && card.season == null && ladder[currentRung(ladder)]?.rung === "verified";
  });
  return ofTheSameMedium(medium, checked)[0] ?? null;
}

/** What a film's sheet says of its request, and whether something of it is really moving. */
export type AcquisitionStanding = { label: string; tone: ChipTone; moving: boolean };

// The rungs a request stands on before anything is taken: it waits for a search.
const BEFORE_THE_GRAB: ReadonlySet<string> = new Set(["requested", "searched"]);

/**
 * Where a film's request stands, for its sheet.
 *
 * « EN COURS » ONLY WHERE SOMETHING MOVES: a film not released yet, a request refused or found nothing for, one that
 * waits for a hand or for the next search are each said for what they are.
 *
 * @param card The film's live card, null when none is.
 * @param follow What its follow serves of its release: paused, the queue holds no card and the follow alone says it.
 * @returns The words and their tone, or null where nothing is asked.
 */
export function acquisitionStanding(
  card: QueueCard | null, follow?: { releaseDate?: string | null; releaseUndated?: boolean; releaseUnread?: boolean },
): AcquisitionStanding | null {
  const still = (label: string, tone: ChipTone): AcquisitionStanding => ({ label, tone, moving: false });
  // WHAT CAME IS ANOTHER FILM: the sheet says what was taken, never that this one is on its way, and never that it
  // was downloaded, whether the triage left that download or not.
  if (card?.takenInstead !== undefined)
    return still(i18next.t("screens.media.acquisitionTakenInstead", { taken: card.takenInstead }), "warning");
  // DOWNLOADED AND NEVER FILED: « en cours » would promise an arrival nothing will bring.
  if (card !== null && leftByTheTriage(card)) return still(i18next.t("screens.media.acquisitionNotFiled"), "warning");
  const release = card !== null && awaitsRelease(card) ? card : card === null && follow !== undefined && awaitsRelease(follow) ? follow : null;
  if (release !== null) {
    const date = dateLabel(release.releaseDate);
    return still(date === null
      ? i18next.t(release.releaseUnread === true ? "screens.media.acquisitionAwaitedUnread" : "screens.media.acquisitionAwaitedUndated")
      : i18next.t("screens.media.acquisitionAwaited", { date }), "upcoming");
  }
  if (card === null) return null;
  if (card.foundNothing === true)
    return still(nothingToTakeWord(card, i18next.t), "neutral");
  if (isBlock(card)) return still(i18next.t("screens.media.acquisitionToHandle"), "warning");
  const ladder = card.ladder ?? [];
  const rung = ladder.length > 0 ? ladder[currentRung(ladder)] : undefined;
  if (rung !== undefined && BEFORE_THE_GRAB.has(rung.rung) && rung.state !== "now")
    return still(i18next.t("surfaces.ladder.searchAwaited"), "neutral");
  // LEFT THE CLIENT BEFORE ITS END: nothing runs until it is searched for again.
  if (rung?.download?.state === "removed") return still(i18next.t("surfaces.download.chip.removed"), "warning");
  return { label: i18next.t("screens.media.acquisitionInFlight"), tone: "info", moving: true };
}

/**
 * Where a film's live request stands, in the words its sheet says it with.
 *
 * @param card The film's live card.
 * @returns The words.
 */
export function requestWords(card: QueueCard): string {
  return acquisitionStanding(card)?.label ?? i18next.t("screens.media.acquisitionInFlight");
}
