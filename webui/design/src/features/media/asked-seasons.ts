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
import { isBlock, liveCards, plexCheckOwed } from "../../lib/arrival-slots";
import { useFlights } from "../../lib/acts-in-flight";
import { seasonsInFlight } from "./season-ask-key";
import { isSetAside } from "../../lib/set-aside";
import { ofMedium } from "../../lib/film-request";
import { currentRung } from "../../lib/current-rung";
import type { DownloadStanding } from "../../lib/download-standing";
import type { QueueCard } from "../../lib/engine-queue";
import { useAcquisitionQueue, type AcquisitionQueue } from "../../lib/queue";
import { saidMissing, type SeasonAsks } from "../../lib/season-rows";
import { useStoreContent } from "../../lib/store-access";

// The ladder's first rung: a recovery standing there has only been asked for.
const REQUESTED = "requested";

// The search's rung: past it, a release was found.
const SEARCHED = "searched";

// A rung the card never lived: « requested » skipped is a tunnel nobody asked for.
const SKIPPED = "skipped";

/**
 * One season's live recovery: whether anyone asked for it — a tunnel of a torrent added
 * by hand carries no ask — and the rung its card stands on past the ask.
 */
export type SeasonRecovery = {
  asked: boolean; rung: string | null;
  /** How that rung stands: under way it is named as such, « téléchargement », never « téléchargé ». */
  state: string;
  /** On « téléchargement » while it is not done: where the download stands. */
  download?: DownloadStanding | null;
  /** It stopped, for a person or an outside cause: « À traiter » draws its card. */
  stopped?: boolean;
  /** Its last search concluded and nothing is being grabbed: the row says that, not a rung it has not reached. */
  foundNothing?: boolean;
  /** The releases found all fail his profile: the row says that, never « rien trouvé » (row 616). */
  allFiltered?: boolean;
  /** What that search found and what refused it: the row names a cost limit, never « hors profil » over it. */
  searchRefusals?: QueueCard["searchRefusals"];
  /**
   * Its ask waits in the supervisor's queue, as its served card says (`searchQueued`): the row says
   * « En file » from it, on every device and after a reload — the browser keeps no mark of its own.
   */
  queued?: boolean;
  /** Filed, its Plex check owed: the recovery ends once the library's count holds the season. */
  filed?: boolean;
  /** Its torrent was removed from the client: nothing brings the season, the row says so and offers it again. */
  removed?: boolean;
  /** Nobody asked for it but its follow, and no release is found yet. */
  byItself?: boolean;
  /** Its request stands with no card: its last search ended with nothing, and nothing moves before the next one. */
  waits?: boolean;
};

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
  // AND THE SEASONS FOUND, WAITING FOR THEIR TURN TO BE TAKEN: they stand in the list of what may be taken, and said
  // nothing on their row for as long as the other seasons were searched (30 to 46 s, 2026-12-30).
  const found = (queue.takeable ?? []).filter((card) => !isSetAside(card));
  for (const card of [...found, ...liveCards(queue)]) {
    if (!ofMedium(card, title, ids) || card.season == null || card.episode != null) continue;
    const ladder = card.ladder ?? [];
    const foundNothing = card.foundNothing === true;
    const at = ladder.length > 0 ? ladder[currentRung(ladder, { foundNothing })] : { rung: REQUESTED, state: "done" };
    const standing = at.rung;
    const asked = !ladder.some((rung) => rung.rung === REQUESTED && rung.state === SKIPPED);
    seasons.set(card.season, {
      asked, rung: standing === REQUESTED ? null : standing, state: at.state, foundNothing,
      ...("download" in at && at.download != null ? { download: at.download } : {}),
      ...(isBlock(card) ? { stopped: true } : {}),
      allFiltered: card.allFiltered === true,
      ...(card.searchRefusals === undefined ? {} : { searchRefusals: card.searchRefusals }),
      queued: card.searchQueued === true,
      ...(card.trigger !== "manual" && (standing === REQUESTED || standing === SEARCHED) ? { byItself: true } : {}),
      ...(plexCheckOwed(card) ? { filed: true } : {}),
      // As the server's figures count it missing (`on_its_way.py`, the same reading).
      ...("download" in at && at.download?.state === "removed" ? { removed: true } : {}),
    });
  }
  return seasons;
}

/**
 * The seasons of one medium being recovered whole, for a surface drawing its rows.
 *
 * A TAP COUNTS BEFORE ITS CARD: from « Récupérer la saison » to the queue read again, the season is « Demandée » on every
 * surface, a panel closed and opened again included, since the asks in flight are the application's.
 *
 * @param title The medium.
 * @param ids The medium's provider identity, when known.
 * @param key The key its asks are addressed by, null where its act carries none.
 * @param asks What the seasons read says of them. The seasons whose request stands: the queue has no card for one
 *     searched in vain, which read « Demandée » and then missing from one minute to the next. Undefined until read.
 * @returns Each season's recovery, redrawn when the queue is read again or an ask is tapped.
 */
export function useAskedSeasons(
  title: string, ids: Record<string, unknown> | undefined, key: string | null, asks?: SeasonAsks,
): Map<number, SeasonRecovery> {
  const scenario = useStoreContent((content) => (content.state.scen === "loaded" ? "loaded" : ""));
  const { data } = useAcquisitionQueue(scenario);
  const flights = useFlights();
  const seasons = askedSeasons(data, title, ids);
  for (const [season, one] of seasons) {
    // A FOLLOW LOOKS FOR IT AGAIN BY ITSELF, once searched in vain: missing, before, while and after that search. Its
    // release taken, the seasons read may say so before the queue does: its mark stays, and goes on to the next step.
    if (one.byItself && saidMissing(asks, season)) seasons.delete(season);
  }
  const free = (season: number) => seasons.get(season)?.removed ?? !seasons.has(season);
  for (const season of seasonsInFlight(flights, key)) {
    if (free(season)) seasons.set(season, { asked: true, rung: null, state: "done" });
  }
  for (const season of asks?.asked ?? []) {
    if (free(season)) seasons.set(season, { asked: true, rung: "searched", state: "pending", waits: true });
  }
  return seasons;
}
