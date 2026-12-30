// That a season is taken whole for the few episodes the library lacks, in the one sentence every surface says it with:
// the acquisition's card, its journey and its follow's panel.
import i18next from "i18next";
import type { components } from "../contract/types";
import { seasonCode } from "./arrival-slots";
import { sizeOf } from "./byte-size";

type QueueCard = components["schemas"]["QueueCard"];

/**
 * What a season held for the most part is taken whole for, and the size of what comes again.
 *
 * @param card The season's card; absent where none is served.
 * @returns The sentence; null for a card that takes no season so.
 */
export function wholeSeasonSaid(card: Pick<QueueCard, "season" | "wholeSeason"> | null | undefined): string | null {
  const whole = card?.wholeSeason;
  if (card == null || whole === undefined) return null;
  const missing = whole.missing.map((episode) => seasonCode({ season: card.season, episode })).join(", ");
  const { aired } = whole;
  const held = aired - whole.missing.length;
  return whole.sizeBytes === undefined ? i18next.t("surfaces.card.wholeSeason", { missing, held, aired })
    : i18next.t("surfaces.card.wholeSeasonSized", { missing, held, aired, size: sizeOf(whole.sizeBytes) });
}
