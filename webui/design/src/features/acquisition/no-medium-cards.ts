// The cards of « À traiter » that stand for no medium: a tracker that does not answer, a torrent whose files left the
// disk, the automatic trigger turned off. What each says, and the door its panel offers.
import i18next from "i18next";
import type { LostSeed, TrackerOutage } from "../../lib/arrival-slots";
import { momentOf } from "../../lib/clock";
import { lostSeedSaid } from "../../lib/lost-seed";
import type { Rights } from "../../lib/rights";
import { icons } from "../../lib/shell-doors";
import { trackerName } from "../../lib/tracker-name";
import { cardMarkup } from "../../ui/card-markup";
import { escapeMarkup } from "../../ui/markup";
import { posterArtworkMarkup } from "../../ui/poster";
import {
  DIAL_SEPARATOR, REASON_LINES, RUNG_TONE, TRACKERS_PAGE, TRACKERS_TAB, TRACKER_DOOR, readUnless, systemDoor, type CardDoor,
} from "./card-markup";
import type { TriggerHold } from "./trigger-wait";

// What a tracker's card is marked by, among the cards that are no medium (R46).
const NON_MEDIUM_TRACKER = "tracker";
// The tone of an outage's chip: the engine lifts it on its own, so it WAITS (DECIDED 3).
const OUTAGE_TONE = RUNG_TONE.waiting;

/**
 * An outage's act: the door to its tracker, drawn when the account may open the Trackers page (§ 17).
 *
 * @param outage The outage.
 * @param rights What the account may do.
 * @returns The door, or none.
 */
export function outageCardAct(outage: TrackerOutage, rights: Rights): CardDoor | undefined {
  if (!rights.holds(TRACKER_DOOR.right)) return undefined;
  return {
    label: i18next.t(TRACKER_DOOR.label),
    attributes: { "data-go": TRACKERS_PAGE, "data-dial": `${TRACKERS_TAB}${DIAL_SEPARATOR}${outage.tracker}` },
    ...readUnless(rights, TRACKER_DOOR.settles),
  };
}

/**
 * An outage's chip.
 *
 * @returns Its tone and its words.
 */
export const outageChip = () => ({ tone: OUTAGE_TONE, label: i18next.t("surfaces.ladder.causeShort.tracker_unreachable") });

/**
 * Why an outage's searches wait, then what lifts it.
 *
 * @param outage The outage.
 * @returns The sentences, whole: the card holds two lines of them, its panel all.
 */
export function outageSaid(outage: TrackerOutage): string {
  const values = { tracker: trackerName(outage.tracker), count: outage.waiting };
  const cause = outage.since == null
    ? i18next.t("screens.acquisition.outage.cause", values)
    : i18next.t("screens.acquisition.outage.causeSince", { tracker: values.tracker, time: momentOf(outage.since) });
  return `${cause} ${i18next.t("screens.acquisition.outage.lift", values)}`;
}

/**
 * What an outage is called, and how much it holds.
 *
 * @param outage The outage.
 * @returns The title and the line under it.
 */
export function outageNamed(outage: TrackerOutage): { title: string; held: string } {
  const values = { tracker: trackerName(outage.tracker), count: outage.waiting };
  return {
    title: i18next.t("screens.acquisition.outage.title", values),
    held: i18next.t(outage.waiting === 0 ? "screens.acquisition.outage.none" : "screens.acquisition.outage.waiting", values),
  };
}

/**
 * ONE CARD PER TRACKER THAT DOES NOT ANSWER (ruling A of 2026-12-10: « Une seule
 * carte pour la panne (« C411 injoignable — 9 recherches en attente »), avec sa
 * cause, où la régler, et la reprise automatique »). Its title names the
 * tracker, its subtitle the acquisitions it holds — searches and tunnels — its
 * reason line the cause and the lift; its panel (`panel-no-medium.ts`) says both whole and leads
 * where it is settled, when the account may open the Trackers page (§ 17).
 *
 * @param outage The outage, as the queue serves it.
 * @returns The card's markup.
 */
export function outageCardMarkup(outage: TrackerOutage): string {
  const { title, held } = outageNamed(outage);
  const opens = { "data-panel": `outage:${outage.tracker}` };
  return cardMarkup({
    title,
    // NO MEDIUM, NO SHEET (R46): a tracker's card says it is not a medium, and its picture — the
    // tracker's icon over its name — opens what the rest of the card does.
    attributes: { "data-outage": outage.tracker, "data-nonmedia": NON_MEDIUM_TRACKER },
    side: { picture: posterArtworkMarkup({ source: undefined, icon: icons.transfer, label: trackerName(outage.tracker) }), attributes: { "aria-label": title, ...opens } },
    body: opens,
    subtitle: held,
    reason: escapeMarkup(outageSaid(outage)),
    chip: outageChip(),
    dense: REASON_LINES.stopped,
  });
}

// What a lost seed's card is marked by, among the cards that are no medium (R46).
const NON_MEDIUM_TORRENT = "torrent";

/**
 * ONE CARD PER TORRENT WHOSE FILES LEFT THE DISK while its seeding was owed: the client still holds it, sends
 * nothing, and its tracker counts the obligation broken. Its reason says the two ways out, his alone — put the
 * files back, or remove the torrent; the card opens the torrent's panel, where both are read. FILES PUT BACK SEED
 * NOTHING until the client checks them: the card stays, and asks for that check. The server serves it only to an
 * account that sees the trackers.
 *
 * @param lost The torrent, as the queue serves it.
 * @returns The card's markup.
 */
export function lostSeedCardMarkup(lost: LostSeed): string {
  const name = trackerName(lost.tracker);
  // ITS TORRENT'S PANEL, where its removal stands.
  const opens = { "data-panel": `torrent:${lost.infoHash}:${lost.tracker}` };
  return cardMarkup({
    title: lost.title,
    attributes: { "data-lost-seed": lost.infoHash, "data-nonmedia": NON_MEDIUM_TORRENT },
    side: { picture: posterArtworkMarkup({ source: undefined, icon: icons.transfer, label: name }), attributes: { "aria-label": lost.title, ...opens } },
    body: opens,
    subtitle: i18next.t("screens.acquisition.lostSeed.subtitle", { tracker: name }),
    reason: escapeMarkup(lostSeedSaid(lost)),
    chip: lost.filesBack
      ? { tone: "warning", label: i18next.t("screens.acquisition.lostSeed.backChip") }
      : { tone: "danger", label: i18next.t("screens.acquisition.lostSeed.chip") },
    dense: REASON_LINES.stopped,
  });
}

// What the trigger's hold is marked by, among the cards that are no medium (R46).
const NON_MEDIUM_TRIGGER = "trigger";
// Système's pipeline section, where a person turns the trigger back on.
const PIPELINE_SECTION = "pipeline";

/**
 * The trigger's hold's act: Système's pipeline section, where a person turns it back on.
 *
 * @param hold The hold.
 * @param rights What the account may do.
 * @returns The door; none where the configuration turned it off, nor for an account that may not open Système.
 */
export function triggerHoldCardAct(hold: TriggerHold, rights: Rights): CardDoor | undefined {
  if (hold.reason !== "person") return undefined;
  const door = systemDoor("screens.acquisition.triggerHold.door", PIPELINE_SECTION, ["pipeline.control"]);
  if (!rights.holds(door.right)) return undefined;
  return {
    label: i18next.t(door.label), attributes: door.attributes({ rung: "", state: "waiting" }) ?? {},
    ...readUnless(rights, door.settles),
  };
}

/**
 * The trigger's hold's chip.
 *
 * @returns Its tone and its words.
 */
export const triggerHoldChip = () => ({ tone: RUNG_TONE.waiting, label: i18next.t("screens.acquisition.triggerHold.chip") });

/**
 * What the trigger's hold is called, and how much it holds.
 *
 * @param hold The hold.
 * @returns The title and the line under it.
 */
export function triggerHoldNamed(hold: TriggerHold): { title: string; held: string } {
  return {
    title: i18next.t("screens.acquisition.triggerHold.title"),
    held: i18next.t("screens.acquisition.triggerHold.waiting", { count: hold.waiting }),
  };
}

/**
 * Why the trigger is off, where it is turned back on, and what starts again then.
 *
 * @param hold The hold.
 * @returns The sentences.
 */
export function triggerHoldSaid(hold: TriggerHold): string {
  return `${i18next.t(`screens.acquisition.triggerHold.cause.${hold.reason}`)} ${i18next.t(`screens.acquisition.triggerHold.lift.${hold.reason}`)}`;
}

/**
 * ONE CARD FOR THE AUTOMATIC TRIGGER'S HOLD (row 403; operator-method, « chaque carte dit sa
 * cause, ce qui la lève et où elle se règle »), as a tracker's outage is one (ruling A). Its title
 * names the trigger off, its subtitle the downloads it holds, its reason line the cause, where it
 * is turned back on and the auto-resume. Turned off by a person, its panel leads to Système's
 * pipeline section, where the account may open Système (§ 17); off by the configuration, no
 * lever in the interface turns it on, so it offers no door.
 *
 * @param hold The hold.
 * @returns The card's markup.
 */
export function triggerHoldCardMarkup(hold: TriggerHold): string {
  // THE PICTURE NAMES IT SHORT: the title's long words would be cut at a poster's width.
  const picture = i18next.t("screens.acquisition.triggerHold.picture");
  const { title, held } = triggerHoldNamed(hold);
  const opens = { "data-panel": `trigger-hold:${hold.reason}` };
  return cardMarkup({
    title,
    attributes: { "data-trigger-hold": hold.reason, "data-nonmedia": NON_MEDIUM_TRIGGER },
    side: { picture: posterArtworkMarkup({ source: undefined, icon: icons.pause, label: picture }), attributes: { "aria-label": title, ...opens } },
    body: opens,
    subtitle: held,
    reason: escapeMarkup(triggerHoldSaid(hold)),
    chip: triggerHoldChip(),
    dense: REASON_LINES.stopped,
  });
}
