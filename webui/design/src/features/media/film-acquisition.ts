// THE LIVE ACQUISITION OF A FILM, read by the medium's key — what its sheet says « en cours » from.
//
// A film added, then un-followed while its download runs, has no follow and is not in the library
// yet: its sheet read « Dans votre médiathèque non », « Suivi inactif », and offered « Ajouter »
// over the running acquisition. Its card is live in the queue, and it is the medium's by its
// title or by a provider id it shares with it — the test the season rows use (`askedSeasons`) —
// and by its kind: a series' card is never a film's.
import i18next from "i18next";
import { awaitsRelease, isBlock, liveCards } from "../../lib/arrival-slots";
import { dateLabel } from "../../lib/clock";
import { currentRung } from "../../lib/current-rung";
import { filteredWord } from "../../lib/follow-outcome";
import type { ChipTone } from "../../ui/variants";
import type { QueueCard } from "../../lib/engine-queue";
import { useAcquisitionQueue, type AcquisitionQueue } from "../../lib/queue";
import { useStoreContent } from "../../lib/store-access";

/**
 * Whether a card is the medium's: by its title, else by a provider id it shares with the medium.
 *
 * @param card A live card.
 * @param title The medium, as the queue names it.
 * @param ids The medium's provider identity, when known.
 * @returns True when it is.
 */
export function ofMedium(card: QueueCard, title: string, ids: Record<string, unknown> | undefined): boolean {
  if (card.title === title) return true;
  const own = card.ids as Record<string, unknown> | null | undefined;
  if (own == null || ids == null) return false;
  return Object.entries(own).some(([provider, value]) => value != null
    && ids[provider] != null && String(ids[provider]) === String(value));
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
  card: QueueCard | null, follow?: { releaseDate?: string | null; releaseUndated?: boolean },
): AcquisitionStanding | null {
  const still = (label: string, tone: ChipTone): AcquisitionStanding => ({ label, tone, moving: false });
  const release = card !== null && awaitsRelease(card) ? card : card === null && follow !== undefined && awaitsRelease(follow) ? follow : null;
  if (release !== null) {
    const date = dateLabel(release.releaseDate);
    return still(date === null ? i18next.t("screens.media.acquisitionAwaitedUndated")
      : i18next.t("screens.media.acquisitionAwaited", { date }), "upcoming");
  }
  if (card === null) return null;
  if (card.foundNothing === true)
    return still(card.allFiltered === true ? filteredWord(card.searchRefusals, i18next.t)
      : i18next.t("surfaces.ladder.foundNothing"), "neutral");
  if (isBlock(card)) return still(i18next.t("screens.media.acquisitionToHandle"), "warning");
  const ladder = card.ladder ?? [];
  const rung = ladder.length > 0 ? ladder[currentRung(ladder)] : undefined;
  if (rung !== undefined && BEFORE_THE_GRAB.has(rung.rung) && rung.state !== "now")
    return still(i18next.t("screens.media.acquisitionWaits"), "neutral");
  return { label: i18next.t("screens.media.acquisitionInFlight"), tone: "info", moving: true };
}

/**
 * The live card of a film, for its sheet: what says « acquisition en cours » and leads to the card.
 *
 * @param title The medium.
 * @param ids The medium's provider identity, when known.
 * @returns The card, redrawn when the queue is read again; null when none is live.
 */
export function useLiveCard(title: string, ids?: Record<string, unknown>): QueueCard | null {
  const scenario = useStoreContent((content) => (content.state.scen === "loaded" ? "loaded" : ""));
  const { data } = useAcquisitionQueue(scenario);
  return liveCardOf(data, title, ids);
}
