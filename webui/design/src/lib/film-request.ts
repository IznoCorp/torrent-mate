// THE LIVE ACQUISITION OF A FILM, read by the medium's key — what its sheet, its card in the « + » screen and that
// card's panel all say « en cours » from.
//
// A film added, then un-followed while its download runs, has no follow and is not in the library
// yet: its sheet read « Dans votre médiathèque non », « Suivi inactif », and offered « Ajouter »
// over the running acquisition. Its card is live in the queue, and it is the medium's by its
// title or by a provider id it shares with it — the test the season rows use (`askedSeasons`) —
// and by its kind: a series' card is never a film's.
import i18next from "i18next";
import { awaitsRelease, isBlock, leftByTheTriage, liveCards } from "./arrival-slots";
import { dateLabel } from "./clock";
import { followsIt, type Shared } from "./co-followers";
import { currentRung } from "./current-rung";
import { nothingToTakeWord } from "./follow-outcome";
import type { ChipTone } from "../ui/variants";
import type { QueueCard } from "./engine-queue";
import type { AcquisitionQueue } from "./queue";
import type { Rights } from "./rights";

/**
 * Whether a card is the medium's: by a provider id where one provider names both, else by its title.
 *
 * TWO MEDIA SHARE A TITLE: where one provider numbers both apart, the title they share says nothing.
 *
 * @param card A live card.
 * @param title The medium, as the queue names it.
 * @param ids The medium's provider identity, when known.
 * @returns True when it is.
 */
export function ofMedium(card: QueueCard, title: string, ids: Record<string, unknown> | undefined): boolean {
  const own = (card.ids ?? {}) as Record<string, unknown>;
  const shared = Object.keys(own).filter((provider) => own[provider] != null && ids?.[provider] != null);
  if (shared.length === 0) return card.title === title;
  return shared.some((provider) => String(ids?.[provider]) === String(own[provider]));
}

/**
 * The live card of a film: its acquisition, on its way or stopped for a hand.
 *
 * NEVER A SERIES' CARD. A series' folder card has no season either, a provider numbers films and
 * series apart (the same `tmdb` number names one of each) and two media may share a title: read
 * without its kind, such a card made the film's sheet say « en cours » and withdrew « Ajouter ».
 * A card nothing says the kind of (a folder no acquisition asked for) stays eligible.
 *
 * @param queue The queue as the server answered it.
 * @param title The medium, as the queue names it.
 * @param ids The medium's provider identity, when known: a card titled by its release is matched by it.
 * @returns The card, or null when no acquisition of the medium is live.
 */
export function liveCardOf(
  queue: AcquisitionQueue | undefined, title: string, ids?: Record<string, unknown>,
): QueueCard | null {
  if (queue === undefined) return null;
  return liveCards(queue)
    .find((card) => card.kind !== "show" && card.season == null && ofMedium(card, title, ids)) ?? null;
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
    || (follow.ownQuality != null && (held == null || parseInt(follow.ownQuality, 10) > parseInt(held, 10)));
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
