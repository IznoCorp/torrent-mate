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
  const facts = {
    missing: whole.missing.map((episode) => seasonCode({ season: card.season, episode })).join(", "),
    held: whole.aired - whole.missing.length,
    aired: whole.aired,
  };
  return whole.sizeBytes === undefined ? i18next.t("surfaces.card.wholeSeason", facts)
    : i18next.t("surfaces.card.wholeSeasonSized", { ...facts, size: sizeOf(whole.sizeBytes) });
}
