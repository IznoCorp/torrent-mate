// The act of a film's request that brought another film: it searches the one asked for again, on the person's tap only.
//
// ONE ACT for the request's card, the card of the file corrected and their panels: following the film again, which
// dates its ask from now. Nothing does it by itself: a second download is their ratio.
import i18next from "../../i18n";
import type { Action, PanelBlock } from "../../ui/panel/contract";
import { icons } from "../../lib/shell-doors";
import { offeredActs } from "./act-rights";
import { heldRights } from "../../lib/account";
import type { MediumCardFoot } from "./card-markup";

/**
 * The foot that searches the film asked for again.
 *
 * @param title The film asked for.
 * @param ids Its provider ids; absent while nothing is to be asked again.
 * @returns The foot, or undefined.
 */
export function searchAgainFoot(title: string | undefined, ids: unknown): MediumCardFoot | undefined {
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
 * @returns The panel's block, or none where the account may not ask.
 */
export function askAgainBlocks(title: string | undefined, ids: unknown): PanelBlock[] {
  const foot = searchAgainFoot(title, ids);
  if (foot === undefined) return [];
  const act: Action = {
    text: foot.label, icone: icons.refresh, ton: "primary",
    target: { follow: title!, fkind: "movie", followIds: JSON.stringify(ids) },
  };
  const acts = offeredActs([act], {}, heldRights());
  return acts.length === 0 ? [] : [{ type: "actions", actions: acts }];
}
