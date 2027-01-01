// What a card of « En cours » offers the account. The card draws none of it: its panel leads with these acts
// (`card-acts.ts`), since an act on a card made it half as tall again.
import i18next from "i18next";
import type { QueueCard } from "../../lib/engine-queue";
import type { Rights } from "../../lib/rights";
import { seasonEpisodesCardAct } from "../../lib/season-episodes";
import { offeredActs } from "./act-rights";
import type { CardAct } from "./card-markup";
import { episodeSetAsideCardAct } from "./episode-set-aside";
import { filingAbandonCardAct } from "./filing-abandon";
import { followOffered } from "./follow-offer";
import { requestDropCardAct } from "./request-drop";
import { removedSearchCardAct, searchAgainCardAct } from "./search-again-act";
import type { Follow } from "./types";

/**
 * The acts of a card on its way.
 *
 * @param card The card.
 * @param follows The follows held, undefined while unread.
 * @param rights What the account may do.
 * @returns The acts offered, in order; none for a card that only moves.
 */
export function nowActs(card: QueueCard, follows: Follow[] | undefined, rights: Rights): CardAct[] {
  const acts = [
    // « Suivre », PROPOSED on an arrived series nobody follows (ruling 1).
    // IT SAYS THAT NOBODY FOLLOWS THE SHOW: never before the follows are read.
    follows !== undefined && followOffered(card, follows)
      ? {
          label: i18next.t("screens.acquisition.followFoot"),
          attributes: { "data-follow": card.title, "data-follow-ids": JSON.stringify(card.ids) },
        }
      : undefined,
    searchAgainCardAct(card.askedFor, card.askedForIds),
    removedSearchCardAct(card),
    seasonEpisodesCardAct(card),
    // « Abandonner la demande » on a one-off its asker may still drop, nothing grabbed (row 1016).
    requestDropCardAct(card, card.title, rights.id),
    episodeSetAsideCardAct(card, card.title),
    filingAbandonCardAct(card),
  ].filter((act) => act !== undefined);
  return offeredActs(acts, card, rights);
}
