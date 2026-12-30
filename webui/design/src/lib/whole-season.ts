// Why the engine asked a season whole, in the one sentence every surface says it with: the acquisition's card, its
// journey and its follow's panel.
import i18next from "i18next";
import type { components } from "../contract/types";
import { seasonCode } from "./arrival-slots";
import { sizeOf } from "./byte-size";

type QueueCard = components["schemas"]["QueueCard"];

/**
 * The episodes a season was asked whole for, the pack's size once known, and what of it was here already.
 *
 * @param card The season's card; absent where none is served.
 * @returns The sentence; null for a card whose season the engine did not ask so.
 */
export function wholeSeasonSaid(card: Pick<QueueCard, "season" | "wholeSeason"> | null | undefined): string | null {
  const whole = card?.wholeSeason;
  if (card == null || whole === undefined) return null;
  const episodes = whole.episodes.map((episode) => seasonCode({ season: card.season, episode })).join(", ");
  const said = whole.sizeBytes === undefined ? i18next.t("surfaces.card.wholeSeason", { episodes })
    : i18next.t("surfaces.card.wholeSeasonSized", { episodes, size: sizeOf(whole.sizeBytes) });
  if (whole.held === 0) return said;
  return `${said} ${i18next.t("surfaces.card.wholeSeasonHeld", { held: whole.held, aired: whole.aired })}`;
}
