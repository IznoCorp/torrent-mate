// THE JOURNEYS OF ONE MEDIUM, under way then settled, and the one act that leads to them.
//
// A SHOW HAS ONE JOURNEY PER SEASON (operator, 2026-12-30): five seasons downloading are five cards in « En cours »,
// and the show's own panel opened the first one alone. One journey is opened; several are listed, each by its season.
import i18next from "i18next";
import { journeysUnderWay, ladderIdOf, seasonCode } from "../../lib/arrival-slots";
import type { QueueCard } from "../../lib/engine-queue";
import { mediumAddress } from "../../lib/medium-address";
import type { AcquisitionQueue } from "../../lib/queue";
import { icons } from "../../lib/shell-doors";
import type { Action } from "../../ui/panel/contract";

/** The kind of the panel that lists them, which is also its address's. */
export const JOURNEYS = "journeys";

/** What the act that leads to them needs: which they are, and the subject their list is addressed by. */
export type JourneysHeld = {
  /** Those under way, a closed one still to read included. */
  cards: readonly QueueCard[];
  /** Those closed that somebody marked seen: still read from here, and saying nothing of where the medium stands. */
  settled?: readonly QueueCard[];
  subject: string;
};

/**
 * How many journeys their list holds.
 *
 * @param journeys The medium's journeys.
 * @returns The number of lines.
 */
export function readableJourneys({ cards, settled = [] }: JourneysHeld): number {
  return cards.length + settled.length;
}

/**
 * What one journey is of, beside the others of its show.
 *
 * @param card The journey's card.
 * @returns « Saison 3 », « S06E02 », else what its card is named by.
 */
export function journeyItem(card: QueueCard): string {
  if (card.season != null && card.episode == null) return i18next.t("screens.releases.seasonHeading", { season: card.season });
  return seasonCode(card) ?? card.secondaryLine ?? card.folderHolds?.join(", ") ?? card.release ?? card.title;
}

/**
 * The journeys of a medium, with what addresses their list.
 *
 * @param queue The queue as it answered, if it has.
 * @param medium The medium: its title, and its identity where one is known.
 * @param isMediums Whether a card is of the medium.
 * @returns Them.
 */
export function journeysOf(
  queue: AcquisitionQueue | undefined,
  medium: { title: string; ids?: Record<string, string | number> | null; kind?: string | null },
  isMediums: (card: QueueCard) => boolean,
): JourneysHeld {
  const address = mediumAddress(medium.title, medium);
  const cards = queue === undefined ? [] : journeysUnderWay(queue, isMediums);
  // ONE LINE PER SHEET: a journey under way speaks for the closed one of its acquisition.
  const sheets = new Set(cards.map(ladderIdOf));
  const settled = (queue?.closed ?? []).filter((card) => {
    const id = ladderIdOf(card);
    if (id === null || sheets.has(id) || !isMediums(card)) return false;
    sheets.add(id);
    return true;
  });
  return { cards, settled, subject: address.slice(address.indexOf(":") + 1) };
}

/**
 * « Voir le parcours », or « Voir les parcours (5) » where there are several.
 *
 * @param journeys The medium's journeys.
 * @returns The act, or null where none is.
 */
export function journeysAct({ cards: underWay, settled = [], subject }: JourneysHeld): Action | null {
  const cards = [...underWay, ...settled];
  if (cards.length === 0) return null;
  if (cards.length > 1) {
    return {
      text: i18next.t("panels.follow.seeJourneys", { total: cards.length }), icone: icons.list,
      target: { panel: `${JOURNEYS}:${subject}` },
    };
  }
  return { text: i18next.t("panels.follow.seeJourney"), icone: icons.list, target: { journey: ladderIdOf(cards[0]) ?? "" } };
}
