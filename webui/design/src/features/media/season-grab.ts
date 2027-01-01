// « Récupérer cette saison » — the verb a season with a hole owes (B-301).
//
// THE SEASON MATRIX SHOWED THE HOLE AND OFFERED NOTHING. It draws « Saison 3 ·
// 6/7 · 1 manquant » and there was no way to ask for the missing episode.
// DOIT-3 is « agir là où l'on observe »; this is where one observes it.
//
// IT LIVES IN `features/media/` BECAUSE THAT IS WHERE THE PANEL IS DRAWN, and
// invariant 7 is absolute: the media feature may not import
// `features/acquisition/`. What it does instead is call the OPERATION — a
// mutation on the contract is not a feature import. `features/media/queries.ts`
// is this feature's own door to the layer, and this is its mutating half.
//
// A FILE OF ITS OWN beside the block it serves, never a growth of
// `panel-seasons.tsx`: a verb is behaviour, the block is drawing, and invariant
// 6 asks for the cut before the ceiling rather than after it.
import { followKeyOf } from "../../lib/follow-key";
import type { QueryClient } from "@tanstack/react-query";
import { forgetUnknownSeason, markSeasonUnknown } from "./season-unknown";
import { refusalCode, refusalWords } from "../../lib/refusal";
import i18next from "i18next";
import { HELD, isRequestFailure, send } from "../../lib/query-client";
import { IN_FLIGHT, fly } from "../../lib/acts-in-flight";
import { followedMedia, panel, toast } from "../../lib/shell-doors";
import { followSegment } from "../../lib/follow-key";
import { keepAsked } from "../../lib/asked-outcomes";
import { followSearch } from "../../lib/search-outcome";
import { seasonAskKey } from "./season-ask-key";
import { FOLLOWS_KEY, QUEUE_KEY } from "../../lib/query-keys";

/** What the operation answers, as the contract declares it. */
type SeasonGrab = {
  season: number;
  absorbedCount: number;
  queued: boolean;
  /** It is on its way, or its search is queued or running: nothing more is queued. */
  reused: boolean;
  runUid: string | null;
};

/**
 * Asks for one season of one follow.
 *
 * WHAT IT SAYS DEPENDS ON WHAT CAME BACK, and that is DOIT-4 rather than a
 * nicety. An ask that arrives while the pipeline is working is QUEUED — the
 * interface says « En file — pipeline en cours » and never « occupé », and it
 * never shows the 409 the backend answers for that case (NE-DOIT-PAS-3, §20).
 * An ask that starts now says so. **A toast is written from the ANSWER, never
 * before it**: a sentence composed optimistically is a sentence that can be
 * right about nothing, which is NE-DOIT-PAS-1 and the defect `data-take` wore
 * for a whole wave.
 *
 * OFFLINE IS NOT A FAILURE. `send` answers `HELD` when the mutation is queued
 * for a network that is not there; saying « asked for » then would be a lie and
 * saying « failed » would be a worse one, so the interface says it is held.
 *
 * Args:
 *     title: The medium, for the words said of it.
 *     season: The season number, 1-based.
 *     key: The medium's key (`<provider>:<providerId>`), which the operation
 *         addresses it by whether or not it is followed (K3-G1) — the one the
 *         tapped act carried (served-state P1), null where it carried none: the
 *         ask is then refused, never found again by the title.
 *     hooks: What the surface does of its answer.
 *
 * Returns:
 *     Whether the ask is WAITING on the pipeline rather than under way. The
 *     caller records it so the season can go on saying so after the message
 *     has gone (DOIT-4's visible half): a sentence shown for four seconds
 *     tells the operator who was looking, and nobody else.
 */
/**
 * Asks for a season and settles every surface that shows it.
 *
 * WHY IT EXISTS RATHER THAN LIVING IN A HANDLER. Two surfaces draw the same
 * season with the same hole — the follow panel and the media sheet's own list —
 * and the queued mark was deliberately put on BOTH. An action drawn on one of
 * them with its behaviour written inline is an action the other cannot offer
 * without copying four steps, and a copied sequence is one that stops agreeing
 * the first time either end moves.
 *
 * THE FOUR STEPS ARE ONE UNIT: ask, remember the wait so the season goes on
 * saying so after the message has gone, re-read the follows the ask moved, and
 * put the open panel back from what came. The last one is the whole of it —
 * without it the surface the operator pressed is the only one that does not
 * know, which is where he was looking.
 *
 * Args:
 *     client: The cache both surfaces read.
 *     title: The followed medium.
 *     season: The season number, 1-based.
 *     key: The medium's key, as the act carried it.
 */
export async function askForSeason(
  client: QueryClient,
  title: string,
  season: number,
  key: string | null,
): Promise<void> {
  // KEYED BY THE MEDIUM'S KEY AND SEASON: season 2 while season 3 is in flight is another ask, and two media of one
  // title are two. A SECOND PRESS IS THE SAME INTENTION: answered with silence, since a refusal would say « occupé » to
  // a legitimate act (NE-DOIT-PAS-3), and nothing on the screen moves for it.
  const asked = await fly(seasonAskKey(key, season), "", () => {
    // THE ROW'S REFUSAL IS THE LAST ASK'S: a new ask takes it down before it answers.
    forgetUnknownSeason(client, title, season);
    return grabSeason(title, season, key, {
      onUnknown: () => markSeasonUnknown(client, title, season),
      // STILL IN FLIGHT UNTIL THE QUEUE IS READ: the row goes from « Demandée » by its tap to « Demandée » by its card.
      onTaken: () => client.invalidateQueries({ queryKey: QUEUE_KEY }),
    });
  });
  if (asked === IN_FLIGHT) return;
  // THE WAIT IS SAID BY THE SEASON'S SERVED CARD (`searchQueued`): the browser keeps no mark of its own, which a reload
  // lost while the ask was still waiting. A season of a series nobody follows has a card too, a one-off's.
  await client.refetchQueries({ queryKey: FOLLOWS_KEY });
  panel?.redraw();
}

// The status a refusal by the account's rights answers with (§ 17).
const FORBIDDEN = 403;

// The refusals said in their own words: a season whose torrent was read as removed, the client silent or holding it
// again; and a paused follow, which no search takes.
const SAID_AS_REFUSED: ReadonlySet<string> = new Set(
  ["acquisition.client_silent", "acquisition.still_arriving", "follow.paused"]);

/**
 * The ask itself, and what is said of its answer; `askForSeason` runs it once per gesture.
 *
 * @param title The medium, for the words said of it.
 * @param season The season number, 1-based.
 * @param key The medium's key, as the act carried it.
 * @param hooks.onUnknown Called when the ask is refused because the show's episode list is not known.
 * @param hooks.onTaken Awaited once the ask is answered, before this ends: the reads that say it on the row.
 * @returns Whether the ask waits on the pipeline.
 */
export async function grabSeason(
  title: string,
  season: number,
  key: string | null,
  { onUnknown, onTaken }: { onUnknown?: () => void; onTaken?: () => Promise<unknown> } = {},
): Promise<boolean> {
  const say = (key: string, values?: Record<string, unknown>) =>
    i18next.t(`verbs.media.${key}`, values ?? {});
  try {
    // THE MEDIUM'S KEY, as the act carried it (K3-G1): a series nobody follows is addressed the same
    // way, which is what a one-off is.
    if (key === null) throw new Error(`no provider identity names ${title}`);
    const answered = await send<SeasonGrab>(
      "POST",
      `/api/v1/acquisition/follows/${followSegment(key)}/seasons/${season}/grab`,
    );
    if (answered === HELD) {
      toast?.show({ message: say("seasonHeld", { season, title }) });
      return false;
    }
    const grab = answered as SeasonGrab | undefined;
    // THE SENTENCE IS CHOSEN, NOT PLURALISED WITH A PARENTHESIS. « 1
    // épisode(s) » makes the reader do the grammar, and this file's own
    // neighbour — the deck's « 1 suggestion de plus » beside « N suggestions de
    // plus » — already writes each number's sentence out. Three and not two,
    // because a season nothing is known about absorbs NOTHING and « 0 épisodes
    // à récupérer » is both wrong in French, where zero takes the singular, and
    // a worse thing to read than saying so.
    //
    // NO FOLLOW IS BEGUN BY THE ASK: a season of a series nobody follows is a
    // one-off acquisition (round 10 Q2), so no sentence says one was.
    //
    // AND EVERY SENTENCE NAMES THE SHOW. An answer held back lands over whatever
    // panel is open by then: « Saison 3 demandée » said over American Dad!'s
    // panel read as about American Dad!, where the ask was Silo's. The take's
    // own sentence already names its show.
    const count = grab?.absorbedCount ?? 0;
    // ON ITS WAY, OR BEING SEARCHED — the engine answers `reused` and queues nothing more: said so, never as a new
    // ask. One searched in vain is searched again, and answers as a new ask does.
    // A ONE-OFF SAYS WHERE IT WENT, as « taken » does (B-562): a season of a
    // series nobody follows becomes a card of its own in « En cours », and the
    // follow's count sentence pointed nowhere. A door not yet filled, or follows never read, say
    // nothing about them, so the follow's sentence stands there.
    const followed = followedMedia?.();
    const oneOff = followed !== undefined && !followed.some((one) => followKeyOf(one) === key);
    const messageKey = grab?.reused
      ? "seasonAlreadyAsked"
      : grab?.queued
      ? "seasonQueued"
      // HELD WHOLE ALREADY: nothing was asked, so there is nothing to follow in « En cours ».
      : count === 0 && grab?.runUid == null
      ? "seasonAskedNone"
      : oneOff
        ? "seasonAskedOneOff"
        : count === 0
        ? "seasonAskedNone"
        : count === 1
          ? "seasonAskedOne"
          : "seasonAsked";
    toast?.show({
      message: say(messageKey, { season, count, title }),
    });
    // WHAT ITS SEARCH CAME TO IS SAID WHEN IT ENDS, as a follow's search is, the page loaded again meanwhile or not.
    if (grab?.runUid) {
      keepAsked(grab.runUid, { kind: "search", title });
      void followSearch(grab.runUid, title);
    }
    await onTaken?.();
    return grab?.queued === true;
  } catch (failure) {
    // THE REFUSAL IS SAID, and it is said as a refusal. Swallowing it would
    // leave the operator looking at a season that never moved with no reason
    // given — the silent failure this interface's own constitution refuses.
    // A 403 SAYS WHY: the account's role does not open the take (§ 17).
    const forbidden = isRequestFailure(failure) && failure.status === FORBIDDEN;
    // AND A SEASON NOBODY CAN COUNT SAYS SO: the show's episode list is not known.
    const unknown = refusalCode(failure) === "acquisition.season_unknown";
    if (unknown) onUnknown?.();
    if (SAID_AS_REFUSED.has(refusalCode(failure) ?? "")) {
      toast?.show({ message: refusalWords(failure, "verbs.media.seasonRefused") });
      return false;
    }
    const refusal = forbidden ? "seasonForbidden" : unknown ? "seasonUnknown" : "seasonRefused";
    toast?.show({ message: say(refusal, { season, title }) });
    return false;
  }
}
