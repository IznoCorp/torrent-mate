// The act of a film's request that brought another film: it searches the one asked for again, on the person's tap only.
//
// ONE ACT for the request's card, the card of the file corrected and their panels: following the film again, which
// dates its ask from now. Nothing does it by itself: a second download is their ratio.
import i18next from "../../i18n";
import type { Action, PanelBlock } from "../../ui/panel/contract";
import { icons } from "../../lib/shell-doors";
import { offeredActs } from "./act-rights";
import { heldRights } from "../../lib/account";
import { FOLLOW_KEY } from "../../lib/act-ids";
import type { QueueCard } from "../../lib/engine-queue";
import { followKeyOf } from "../../lib/follow-key";
import { askRemoved } from "./request-drop";
import type { CardAct } from "./card-markup";

/**
 * The foot that searches the film asked for again.
 *
 * @param title The film asked for.
 * @param ids Its provider ids; absent while nothing is to be asked again.
 * @returns The foot, or undefined.
 */
export function searchAgainCardAct(title: string | undefined, ids: unknown): CardAct | undefined {
  if (title === undefined || ids == null) return undefined;
  return {
    label: i18next.t("screens.acquisition.askAgainFoot", { title }),
    attributes: { "data-follow": title, "data-fkind": "movie", "data-follow-ids": JSON.stringify(ids) },
  };
}

/**
 * The same act, as a panel draws it.
 *
 * @param title The film asked for.
 * @param ids Its provider ids; absent while nothing is to be asked again.
 * @returns The act, or none where the account may not ask.
 */
export function askAgainActs(title: string | undefined, ids: unknown): Action[] {
  const foot = searchAgainCardAct(title, ids);
  if (foot === undefined) return [];
  const act: Action = {
    text: foot.label, icone: icons.refresh, ton: "primary",
    target: { follow: title!, fkind: "movie", "follow-ids": JSON.stringify(ids) },
  };
  return offeredActs([act], {}, heldRights());
}

/**
 * The same act, as a block of the journey's panel.
 *
 * @param title The film asked for.
 * @param ids Its provider ids; absent while nothing is to be asked again.
 * @returns The block, or none where the account may not ask.
 */
export function askAgainBlocks(title: string | undefined, ids: unknown): PanelBlock[] {
  const actions = askAgainActs(title, ids);
  return actions.length === 0 ? [] : [{ type: "actions", actions }];
}

/**
 * The key a card's removed download is searched again under.
 *
 * @param card The card.
 * @returns The follow's key; null while its torrent was not read as removed, and where nobody's ask stands any more.
 */
function removedKey(card: QueueCard | undefined): string | null {
  const removed = card?.ladder?.some((rung) => "download" in rung && rung.download?.state === "removed") === true;
  return card === undefined || !removed || askRemoved(card) ? null : followKeyOf(card);
}

/**
 * The foot of a card whose torrent was removed from qBittorrent: the search it waits for, asked now.
 *
 * @param card The card.
 * @returns The foot, or undefined.
 */
export function removedSearchCardAct(card: QueueCard): CardAct | undefined {
  const key = removedKey(card);
  return key === null ? undefined : {
    label: i18next.t("panels.follow.searchNow"),
    attributes: { "data-search-again": card.title, [`data-${FOLLOW_KEY}`]: key },
  };
}

/**
 * The same act, on the journey's panel.
 *
 * @param card The journey's card, if any.
 * @returns The act, or null.
 */
export function removedSearchAction(card: QueueCard | undefined): Action | null {
  const key = removedKey(card);
  return key === null ? null : {
    text: i18next.t("panels.follow.searchNow"), icone: icons.search, ton: "primary",
    target: { "search-again": card!.title, [FOLLOW_KEY]: key },
  };
}

/**
 * The foot of a request whose stored criteria cannot be read: asked again, which writes ordinary ones in their place.
 *
 * @param card The card.
 * @returns The foot, or undefined.
 */
export function repairAskCardAct(card: QueueCard): CardAct | undefined {
  const key = card.criteriaUnreadable === true ? followKeyOf(card) : null;
  return key === null ? undefined : {
    label: i18next.t("screens.acquisition.repairAskFoot"),
    attributes: { "data-search-again": card.title, [`data-${FOLLOW_KEY}`]: key },
  };
}

/**
 * The same act, on a panel.
 *
 * @param title The medium's title.
 * @param key The follow's key.
 * @returns The act.
 */
export function repairAskAction(title: string, key: string): Action {
  return {
    text: i18next.t("screens.acquisition.repairAskFoot"), icone: icons.refresh, ton: "primary",
    target: { "search-again": title, [FOLLOW_KEY]: key },
  };
}

/**
 * The same act, on a journey's panel.
 *
 * @param card The journey's card, if any.
 * @returns The act, or null.
 */
export function repairAsk(card: QueueCard | undefined): Action | null {
  const key = card?.criteriaUnreadable === true ? followKeyOf(card) : null;
  return key === null ? null : repairAskAction(card!.title, key);
}
