// What taking a release costs in ratio, in words: the one wording of the release
// picker, the torrent's panel, and the acquisition's journey.
//
// IT LIVES IN `lib/` because three features say it and never import each other
// (invariant 7). An unknown cost is said unknown: never a zero, never free.
import i18next from "i18next";
import { sizeOf, written } from "./byte-size";
import type { Schemas } from "./contract-schemas";

/** What taking one release adds to the account's counted download. */
export type RatioCost = Schemas["RatioCost"];

const WHOLE_PERCENT = 100;

/**
 * A release's cost in ratio.
 *
 * @param cost The cost, as the server computed it from what the tracker stated.
 * @returns « 8,4 Gio », « 4,2 Gio (50 % de la taille) » for a part counted, « nul », or « inconnu ».
 */
export function costInWords(cost: RatioCost): string {
  if (cost.costBytes === null || cost.downloadFactor === null) return i18next.t("ratioCost.unknown");
  if (cost.costBytes === 0) return i18next.t("ratioCost.nil");
  const size = sizeOf(cost.costBytes);
  return cost.downloadFactor === 1 ? size : i18next.t("ratioCost.partial", {
    size, percent: written(cost.downloadFactor * WHOLE_PERCENT, 0),
  });
}

/**
 * The same, named: what a chip or a card's mark says.
 *
 * @param cost The cost.
 * @returns « Coût ratio : 8,4 Gio ».
 */
export function costChip(cost: RatioCost): string {
  return i18next.t("ratioCost.named", { cost: costInWords(cost) });
}

/**
 * What the tracker counts for a download already taken, as a sentence.
 *
 * @param cost The cost.
 * @returns The sentence.
 */
export function takenInWords(cost: RatioCost): string {
  if (cost.costBytes === null) return i18next.t("panels.journey.takenUncounted");
  if (cost.costBytes === 0) return i18next.t("panels.journey.takenFree");
  return i18next.t("panels.journey.takenCounted", { size: sizeOf(cost.costBytes) });
}
