// The card of « À traiter » that proposes to leave a show: nothing has come of it for two years, and nothing is announced
// (the operator, 2027-01-02). It is never left by itself: its panel (`panel-long-wait.ts`) offers « Ne plus suivre » and
// « Garder », each follower answering for itself alone.
import i18next from "i18next";
import type { LongWait } from "../../lib/arrival-slots";
import { dateLabel } from "../../lib/clock";
import { posterArtwork } from "../../lib/engine-drawing";
import { sheetLinkAttributes } from "../../lib/held-identity";
import { refOfKey } from "../../lib/membership";
import { icons } from "../../lib/shell-doors";
import { cardMarkup } from "../../ui/card-markup";
import { escapeMarkup } from "../../ui/markup";
import { posterArtworkMarkup } from "../../ui/poster";
import { REASON_LINES, RUNG_TONE } from "./card-markup";

/** The kind its panel is addressed by, its subject the follow's key. */
export const LONG_WAIT_PANEL = "long-wait";

/**
 * The show's provider identifier, read off its key.
 *
 * @param wait The show.
 * @returns It, by provider; none where the key names none.
 */
export function idsOfWait(wait: LongWait): Record<string, string> {
  const ref = refOfKey(wait.key);
  return ref === null ? {} : { [ref.provider]: ref.providerId };
}

/**
 * Why the show is proposed to leave.
 *
 * @param wait The show.
 * @returns The sentence.
 */
export function longWaitSaid(wait: LongWait): string {
  return i18next.t("screens.acquisition.longWait.cause", { date: dateLabel(wait.lastAired) });
}

/**
 * What the show is: its year, where one is known, and its kind.
 *
 * @param wait The show.
 * @returns The line.
 */
export function longWaitLine(wait: LongWait): string {
  return [wait.year, i18next.t("discover.kind.show")].filter((part) => part !== null).join(" · ");
}

/**
 * ONE CARD PER SHOW, without an act: its poster opens its sheet as any medium's, the rest of it its panel.
 *
 * @param wait The show, as the queue serves it.
 * @returns The card's markup.
 */
export function longWaitCardMarkup(wait: LongWait): string {
  return cardMarkup({
    title: wait.title,
    attributes: { "data-long-wait": wait.key },
    side: {
      poster: posterArtworkMarkup(posterArtwork(icons, wait.poster ?? undefined, wait.title, "show")),
      attributes: {
        "aria-label": i18next.t("surfaces.card.sheetOf", { title: wait.title }),
        "data-mediasheet": wait.title,
        ...sheetLinkAttributes(idsOfWait(wait), "show"),
      },
    },
    body: { "data-panel": `${LONG_WAIT_PANEL}:${wait.key}` },
    subtitle: longWaitLine(wait),
    reason: escapeMarkup(longWaitSaid(wait)),
    chip: { tone: RUNG_TONE.waiting, label: i18next.t("screens.acquisition.longWait.chip") },
    dense: REASON_LINES.stopped,
  });
}
