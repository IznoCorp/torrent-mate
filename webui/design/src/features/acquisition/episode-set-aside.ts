// « Ne plus attendre cet épisode » — the act of a followed show's episode whose complete download will never be filed.
//
// A download complete that the arrival watch never takes (kept for seeding only, not this instance's, taken once
// already) left its card in « À traiter » with no act of its own: « Abandonner la demande » ends a film's request or
// a one-off, and a show's follow is more than the episode on the card. Closing the episode's request alone was no way
// out either: the next detection reopens an abandoned request of a standing follow.
//
// The server's `setEpisodeAside` writes a MARK the detection, the search and the grab all read: the episode is not
// asked again, the follow goes on for every other episode, and the torrent stays in the client and goes on seeding.
// « Reprendre », on the season's row of the follow's panel, takes the mark back (`features/media/season-resume.ts`).
// The confirmation says exactly that, and only it calls the operation.
//
// ONE DERIVATION, read by the card's foot, its panel and its journey (one card, one behaviour, R43).
import i18next from "i18next";
import { registerVerb } from "../../lib/verbs";
import { closePanelOf, currentPanel } from "../../lib/panel-opening";
import { dialog, icons, toast } from "../../lib/shell-doors";
import { sharedQueryClient } from "../../lib/query-client";
import { refusalWords } from "../../lib/refusal";
import { followKeyOf, followSegment } from "../../lib/follow-key";
import { leftByTheTriage } from "../../lib/arrival-slots";
import { FOLLOW_KEY, idOn } from "../../lib/act-ids";
import { askRemoved, somethingTaken } from "./request-drop";
import { titledRuns } from "./title-runs";
import { sendVerb } from "./verb-outcome";
import type { MediumCardFoot } from "./card-markup";
import type { Action } from "../../ui/panel/contract";
import { FOLLOWS_KEY, QUEUE_KEY } from "../../lib/query-keys";

/** The act's verb: `data-episode-set-aside` on a foot, `episode-set-aside` in a panel's target. */
export const EPISODE_SET_ASIDE = "episode-set-aside";

/** The attributes the act carries its season and its episode in. */
const SEASON = "set-aside-season";
const EPISODE = "set-aside-episode";

/** The mark of an act on a request nothing was downloaded for: no torrent is spoken of. */
const NOTHING = "set-aside-nothing";

/** Where a one-off asked: the contract's own `via` token. Its request ends by « Abandonner la demande ». */
const ASKED_ONCE = "request";

/** The reads the act moves: the queue its card stood in, the follows, and every follow's completeness. */
const MOVED = [QUEUE_KEY, FOLLOWS_KEY];

/** What the derivation reads of a card. */
type EpisodeCard = {
  ids?: Record<string, number | string> | null;
  kind?: string | null;
  season?: number | null;
  episode?: number | null;
  journeyId?: string | null;
  requester?: { via?: string | null } | null;
  requesters?: readonly { id: string; via?: string | null }[];
  ladder?: readonly { rung: string; state: string; reason?: string | null }[];
};

/** The episode (or the whole season, `episode` null) an act sets aside, and the follow it is one of. */
export type SetAsideUnit = { key: string; season: number; episode: number | null; /** Nothing was downloaded. */ nothing?: true };

/**
 * The episode a card's act sets aside, where the card offers it.
 *
 * @param card The card, as the queue serves it.
 * @returns The unit when the card is a followed show's episode (or season) whose complete download is never filed, or
 *     a followed show's season request nothing was taken for (its way out); else null — a film, a one-off and a removed follow's request end by « Abandonner la demande ».
 */
export function setAsideUnit(card: EpisodeCard): SetAsideUnit | null {
  if (card.kind === "movie" || card.season == null) return null;
  const left = leftByTheTriage(card);
  // A SEASON ASKED WHOLE WITH NOTHING TAKEN holds its episodes back: a person may stop waiting for it.
  const waiting = !left && card.episode == null && card.journeyId == null && !somethingTaken(card);
  if (!left && !waiting) return null;
  const via = (card.requesters ?? [])[0]?.via ?? card.requester?.via;
  // A REMOVED FOLLOW has no show to set an episode aside in: its request ends whole, by « Abandonner la demande ».
  if (via === ASKED_ONCE || askRemoved(card)) return null;
  const key = followKeyOf(card);
  if (key === null) return null;
  return { key, season: card.season, episode: card.episode ?? null, ...(waiting ? { nothing: true as const } : {}) };
}

/**
 * The words the act wears, on a foot and in a panel.
 *
 * @param unit The unit set aside.
 * @returns « Ne plus attendre cet épisode », or « Ne plus attendre cette saison » for a whole season.
 */
export function setAsideLabel(unit: SetAsideUnit): string {
  return i18next.t(`verbs.acquisition.episodeSetAside.${unit.episode === null ? "actSeason" : "act"}`);
}

/**
 * The attributes an act carries: the follow's key, the season and the episode.
 *
 * @param unit The unit set aside.
 * @returns The attributes, without their `data-` prefix.
 */
function carried(unit: SetAsideUnit): Record<string, string> {
  return {
    [FOLLOW_KEY]: unit.key,
    [SEASON]: String(unit.season),
    ...(unit.episode === null ? {} : { [EPISODE]: String(unit.episode) }),
    ...(unit.nothing === true ? { [NOTHING]: "1" } : {}),
  };
}

/**
 * The card's foot that sets the episode aside, where the card offers it.
 *
 * @param card The card.
 * @param title The card's title, the verb's value.
 * @returns The foot, or undefined where the card is no followed show's episode left by the triage.
 */
export function episodeSetAsideFoot(card: EpisodeCard, title: string): MediumCardFoot | undefined {
  const unit = setAsideUnit(card);
  if (unit === null) return undefined;
  const attributes = Object.fromEntries(Object.entries(carried(unit)).map(([name, value]) => [`data-${name}`, value]));
  return { label: setAsideLabel(unit), attributes: { [`data-${EPISODE_SET_ASIDE}`]: title, ...attributes } };
}

/**
 * The panel's act that sets the episode aside — the follow panel's and the journey's, the same as the card's foot.
 *
 * @param card The card the panel stands for, if any.
 * @param title The card's title, the verb's value.
 * @returns The act, or null where the card offers none.
 */
export function episodeSetAsideAction(card: EpisodeCard | undefined, title: string): Action | null {
  const unit = card === undefined ? null : setAsideUnit(card);
  return unit === null ? null
    : { text: setAsideLabel(unit), icone: icons.trash, ton: "danger", target: { [EPISODE_SET_ASIDE]: title, ...carried(unit) } };
}

/**
 * The words said of one unit: « S02E05 », or « la saison 2 ».
 *
 * @param unit The unit set aside.
 * @returns The unit, as a sentence names it.
 */
function unitSaid(unit: SetAsideUnit): string {
  const two = (value: number) => String(value).padStart(2, "0");
  return unit.episode === null
    ? i18next.t("verbs.acquisition.episodeSetAside.seasonSaid", { season: unit.season })
    : `S${two(unit.season)}E${two(unit.episode)}`;
}

/**
 * Sets the episode aside, then says it — or says it is held, refused, or failed.
 *
 * @param title The show, for the words said of it.
 * @param unit The unit the tapped act carried, null where it carried none.
 */
export async function setEpisodeAside(title: string, unit: SetAsideUnit | null): Promise<void> {
  const say = (word: string) =>
    i18next.t(`verbs.acquisition.episodeSetAside.${word}`, { title, unit: unit === null ? "" : unitSaid(unit) });
  // AN ACT THAT CARRIED NO KEY IS REFUSED AND SAID, never found again by its title.
  if (unit === null) return void toast?.show({ message: say("refused") });
  const tappedIn = currentPanel();
  const sent = await sendVerb(
    "POST", `/api/v1/acquisition/followed/${followSegment(unit.key)}/seasons/${unit.season}/set-aside`,
    { episode: unit.episode });
  // HELD: the outbox keeps the act, the episode is still awaited until it is sent, and nothing is read again.
  if (sent.kind === "held") return void toast?.show({ message: say("held") });
  if (sent.kind === "refused") {
    return void toast?.show({ message: refusalWords(sent.failure, "verbs.acquisition.episodeSetAside.refused") });
  }
  if (sent.kind === "failed") {
    // NO ANSWER: the act may still have reached the server, so the reads are marked stale and the next answer
    // shows the truth.
    for (const queryKey of MOVED) await sharedQueryClient?.invalidateQueries({ queryKey, refetchType: "none" });
    return void toast?.show({ message: say("failed") });
  }
  // THE SHEET IT WAS ASKED FROM speaks of a card that is gone: it leaves with it.
  closePanelOf(tappedIn);
  for (const queryKey of MOVED) await sharedQueryClient?.invalidateQueries({ queryKey });
  toast?.show({ message: say(unit.nothing === true ? "doneNothing" : "done") });
}

/**
 * Opens the confirmation that names the episode; nothing is sent before it is confirmed.
 *
 * @param title The show.
 * @param unit The unit the tapped act carried.
 */
export function openSetAsideConfirm(title: string, unit: SetAsideUnit | null): void {
  const values = { title, unit: unit === null ? "" : unitSaid(unit) };
  const say = (word: string) => i18next.t(`verbs.acquisition.episodeSetAside.${word}`, values);
  dialog?.open({
    heading: say("heading"),
    body: [{
      type: "paragraph",
      runs: [...titledRuns(say("bodyBefore"), title), { text: say(unit?.nothing === true ? "bodyAfterNothing" : "bodyAfter") }],
    }],
    actions: [
      { text: say("confirm"), tone: "danger", run: () => setEpisodeAside(title, unit) },
      { text: say("cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

/**
 * The unit a tapped control carries.
 *
 * @param element The control.
 * @returns The unit, or null where the control carries no key or no season.
 */
function unitOn(element: HTMLElement | undefined): SetAsideUnit | null {
  const key = idOn(element, "followKey");
  const season = Number(element?.dataset.setAsideSeason);
  if (key === null || element?.dataset.setAsideSeason === undefined || !Number.isInteger(season)) return null;
  const episode = element.dataset.setAsideEpisode;
  return {
    key, season, episode: episode === undefined ? null : Number(episode),
    ...(element.dataset.setAsideNothing === undefined ? {} : { nothing: true as const }),
  };
}

registerVerb(EPISODE_SET_ASIDE, (title, element) => openSetAsideConfirm(title, unitOn(element)));
