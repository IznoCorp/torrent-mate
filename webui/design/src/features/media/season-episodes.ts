// « Prendre les épisodes » — a season with no pack, taken by the episodes its search found one by one.
//
// NOTHING LEAVES WITHOUT THIS GESTURE (the operator, 2027-01-01): the season's request keeps waiting for a pack until
// someone taps it, or until the day it is asked episode by episode by itself. The server's `takeSeasonEpisodes` turns
// the request into its episodes: those found are taken, the others searched as ordinary episodes, and a pack that
// appears later is not taken on top.
//
// IT LIVES IN `features/media/` because the media sheet and the follow's seasons draw it, and the Acquisition cards
// carry it by its `data-season-episodes` verb (invariant 7: media imports no acquisition).
import i18next from "i18next";
import { registerVerb } from "../../lib/verbs";
import { fly } from "../../lib/acts-in-flight";
import { HELD, isRequestFailure, send, sharedQueryClient } from "../../lib/query-client";
import { icons, panel, toast } from "../../lib/shell-doors";
import type { Action } from "../../ui/panel/contract";
import type { QueueCard } from "../../lib/engine-queue";
import { episodesAloneMissingSaid, episodesAloneSaid, episodesAloneWaitSaid } from "../../lib/follow-outcome";
import { followKeyOf, followSegment } from "../../lib/follow-key";
import { refusalWords } from "../../lib/refusal";
import { keepAsked } from "../../lib/asked-outcomes";
import { followSearch } from "../../lib/search-outcome";
import { FOLLOW_KEY, carriedId, idOn } from "../../lib/act-ids";
import { completenessQuery } from "../../lib/season-rows";
import { FOLLOWS_KEY, QUEUE_KEY } from "../../lib/query-keys";

/** The act's verb: `data-season-episodes` on a foot, `season-episodes` in a panel's target. */
export const SEASON_EPISODES = "season-episodes";

/** The attribute the act carries its season in. */
const SEASON = "episodes-season";

/** What the operation answers of what the gesture did. */
type Taken = { absorbedCount: number; reused: boolean; runUid: string | null };

/**
 * What the act carries beside its verb: the medium's key and the season.
 *
 * @param key The medium's key (`<provider>:<providerId>`), null where nothing identifies it.
 * @param season The season number.
 * @returns The attributes, without their `data-` prefix.
 */
export function episodesTarget(key: string | null, season: number): Record<string, string> {
  return { [FOLLOW_KEY]: carriedId(key), [SEASON]: String(season) };
}

/**
 * Takes the episodes of a season, then says it — or says it is held, refused, or failed.
 *
 * @param title The show, for the words said of it.
 * @param season The season's number.
 * @param key The show's key, null where its act carried none: the act is then refused, and said.
 */
export async function takeSeasonEpisodes(title: string, season: number | null, key: string | null): Promise<void> {
  const say = (word: string, count?: number) =>
    i18next.t(`verbs.media.seasonEpisodes.${word}`, { title, season, count });
  if (key === null || season === null) return void toast?.show({ message: say("refused") });
  // A SECOND PRESS IS THE SAME INTENTION: nothing more is sent while the first is out.
  await fly(`season-episodes:${key}|${season}`, "", async () => {
    try {
      const answer = await send<Taken>(
        "POST", `/api/v1/acquisition/follows/${followSegment(key)}/seasons/${season}/episodes`);
      // HELD: the outbox keeps the act; the season waits for its pack until it is sent.
      if (answer === HELD) return void toast?.show({ message: say("held") });
      const taken = answer as Taken;
      toast?.show({ message: taken.reused ? say("already") : say("done", taken.absorbedCount) });
      if (taken.runUid) {
        keepAsked(taken.runUid, { kind: "search", title });
        void followSearch(taken.runUid, title);
      }
    } catch (error) {
      if (!isRequestFailure(error)) {
        // NO ANSWER: the act may still have reached the server, so the reads below show the truth.
        console.warn("taking a season's episodes failed without an answer", error);
        toast?.show({ message: say("failed") });
      } else {
        toast?.show({ message: refusalWords(error, "verbs.media.seasonEpisodes.refused") });
      }
    }
    await sharedQueryClient?.invalidateQueries({ queryKey: completenessQuery(title).queryKey });
    for (const queryKey of [QUEUE_KEY, FOLLOWS_KEY]) await sharedQueryClient?.invalidateQueries({ queryKey });
    panel?.redraw();
  });
}

/**
 * The card's foot that takes the episodes, where its season's search offers them.
 *
 * @param card The card, as the queue serves it.
 * @returns The foot, or undefined where the card offers no episode.
 */
export function seasonEpisodesFoot(card: {
  title: string; season?: number | null; ids?: Record<string, number | string> | null; kind?: string | null;
  searchRefusals?: { episodesAlone?: unknown };
}): { label: string; solid: true; attributes: Record<string, string> } | undefined {
  if (card.searchRefusals?.episodesAlone === undefined || card.season == null) return undefined;
  const attributes = Object.fromEntries(Object.entries(episodesTarget(followKeyOf(card), card.season))
    .map(([name, value]) => [`data-${name}`, value]));
  return {
    label: i18next.t("verbs.media.seasonEpisodes.act"), solid: true,
    attributes: { [`data-${SEASON_EPISODES}`]: card.title, ...attributes },
  };
}

/**
 * The panel's act that takes the episodes — the same as the card's foot.
 *
 * @param card The card the panel stands for, if any.
 * @returns The act, or null where the card offers no episode.
 */
export function seasonEpisodesAction(card: QueueCard | undefined): Action | null {
  if (card?.searchRefusals?.episodesAlone === undefined || card.season == null) return null;
  return {
    text: i18next.t("verbs.media.seasonEpisodes.act"), icone: icons.check, ton: "primary",
    target: { [SEASON_EPISODES]: card.title, ...episodesTarget(followKeyOf(card), card.season) },
  };
}

/**
 * What the panel says of a season with no pack: what was found, what is missing and why, and until when it waits.
 *
 * @param card The card the panel stands for, if any.
 * @returns The sentences, or null where the card offers no episode.
 */
export function seasonAloneNote(card: QueueCard | undefined): string | null {
  const refusals = card?.searchRefusals;
  const alone = refusals?.episodesAlone;
  if (refusals === undefined || alone === undefined) return null;
  return [`${episodesAloneSaid(alone, i18next.t)}.`, episodesAloneMissingSaid(refusals, i18next.t), episodesAloneWaitSaid(alone, i18next.t)]
    .filter((part) => part !== null).join(" ");
}

registerVerb(SEASON_EPISODES, (title, element) => {
  const season = Number(element.dataset.episodesSeason);
  return takeSeasonEpisodes(title, Number.isInteger(season) ? season : null, idOn(element, "followKey"));
});
