// WHICH SEASONS OF A MEDIUM ARE BEING RECOVERED WHOLE — « Demandée » on the
// season's row, on the media sheet and on the follow panel (Q5).
//
// A WHOLE SEASON'S RECOVERY IS ONE ACQUISITION CARD (the season named, no
// episode), followed or not, asked by a person or launched by the engine. While
// that card is live — on its way, arrived in the staging area, or stopped for his
// hand in « À traiter » — the row says « Demandée » and withdraws the act; it
// goes when the card is shelved, and the fraction then reads the library.
//
// READ FROM THE ONE DERIVATION « En cours » reads (`liveCards`, §13), never from
// one list filtered on one requester, and the season from the card's served
// `season` field, never off its line (DECIDED 5).
//
// A SEASON A TUNNEL CARRIES IS ONE TOO, asked or not (row 414, D20): a pack added in
// qBittorrent opens a tunnel with no acquisition, its card titled with the release's
// name. Matched by the title alone, the row offered « Récupérer la saison N » while
// that season was dispatching. Its card is the medium's by its served identity.
import { liveCards } from "../../lib/arrival-slots";
import { currentRung } from "../../lib/current-rung";
import type { QueueCard } from "../../lib/engine-queue";
import { useAcquisitionQueue, type AcquisitionQueue } from "../../lib/queue";
import { useStoreContent } from "../../lib/store-access";

// The contract's token for an acquisition the engine launched on its own.
const AUTOMATIC = "automatic";

// The ladder's first rung: a recovery standing there has only been asked for.
const REQUESTED = "requested";

// A rung the card never lived: « requested » skipped is a tunnel nobody asked for.
const SKIPPED = "skipped";

/**
 * One season's live recovery: whether anyone asked for it — a tunnel of a torrent added
 * by hand carries no ask — who launched it, and the rung its card stands on past the ask.
 */
export type SeasonRecovery = {
  asked: boolean; automatic: boolean; rung: string | null;
  /** Its last search concluded and nothing is being grabbed: the row says that, not a rung it has not reached. */
  foundNothing?: boolean;
  /** The releases found all fail his profile: the row says that, never « rien trouvé » (row 616). */
  allFiltered?: boolean;
};

/**
 * Whether a card is the medium's: by its title, else by a provider id it shares with the medium.
 *
 * @param card A live card.
 * @param title The medium, as the queue names it.
 * @param ids The medium's provider identity, when known.
 * @returns True when it is.
 */
function ofMedium(card: QueueCard, title: string, ids: Record<string, unknown> | undefined): boolean {
  if (card.title === title) return true;
  const own = card.ids as Record<string, unknown> | null | undefined;
  if (own == null || ids == null) return false;
  return Object.entries(own).some(([provider, value]) => value != null
    && ids[provider] != null && String(ids[provider]) === String(value));
}

/**
 * The seasons of one medium a whole-season recovery is live for.
 *
 * @param queue The queue as the server answered it.
 * @param title The medium, as the queue names it.
 * @param ids The medium's provider identity, when known: a tunnel's card is matched by it.
 * @returns Each season recovered: whether anyone asked for it, whether the engine launched
 *     it (Q19), and where its card stands once past the ask — the row says it, not
 *     « Demandée » alone (row 409, D2).
 */
export function askedSeasons(
  queue: AcquisitionQueue | undefined, title: string, ids?: Record<string, unknown>,
): Map<number, SeasonRecovery> {
  const seasons = new Map<number, SeasonRecovery>();
  if (queue === undefined) return seasons;
  for (const card of liveCards(queue)) {
    if (!ofMedium(card, title, ids) || card.season == null || card.episode != null) continue;
    const ladder = card.ladder ?? [];
    const foundNothing = card.foundNothing === true;
    const standing = ladder.length > 0 ? ladder[currentRung(ladder, { foundNothing })].rung : REQUESTED;
    const asked = !ladder.some((rung) => rung.rung === REQUESTED && rung.state === SKIPPED);
    seasons.set(card.season, {
      asked, automatic: card.trigger === AUTOMATIC, rung: standing === REQUESTED ? null : standing, foundNothing,
      allFiltered: card.allFiltered === true,
    });
  }
  return seasons;
}

/**
 * The seasons of one medium being recovered whole, for a surface drawing its rows.
 *
 * @param title The medium.
 * @param ids The medium's provider identity, when known.
 * @returns Each season's recovery, redrawn when the queue is read again.
 */
export function useAskedSeasons(title: string, ids?: Record<string, unknown>): Map<number, SeasonRecovery> {
  const scenario = useStoreContent((content) => (content.state.scen === "loaded" ? "loaded" : ""));
  const { data } = useAcquisitionQueue(scenario);
  return askedSeasons(data, title, ids);
}
