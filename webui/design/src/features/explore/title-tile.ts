// One listed title, as the library's own tile or its card: a tap opens its sheet, a long press its panel. Where it
// stands is the badge of its corner, or the card's chip.
import i18next from "i18next";

import { dateLabel } from "../../lib/clock";
import { posterArtwork, type EngineDrawing } from "../../lib/engine-drawing";
import { sheetLinkAttributes } from "../../lib/held-identity";
import { svgIcon } from "../../lib/markup-text";
import { mediumAddress } from "../../lib/medium-address";
import { cardMarkup } from "../../ui/card-markup";
import { posterArtworkMarkup } from "../../ui/poster";
import { tileMarkup } from "../../ui/tile";
import type { ChipTone, TileBadgeTone } from "../../ui/variants";
import { markOf, type FollowedKeys, type Mark } from "./shape";
import type { ExploreTitle } from "./types";

const TONES = { held: "success", followed: "info", partial: "warning", unknown: "neutral" } as const satisfies
  Record<Exclude<Mark, "missing">, TileBadgeTone & ChipTone>;
/** The followed corner's drawing: a bookmark. */
const BOOKMARK = '<path d="M6 4h12v17l-6-4.5L6 21z" fill="currentColor"/>';

/** What is said of where a title stands, empty for one that is only absent. */
function standing(title: ExploreTitle, mark: Mark): string {
  const word = (key: string, values: Record<string, unknown> = {}) => i18next.t(`screens.explore.word.${key}`, values);
  if (mark === "partial" && title.heldSeasons !== undefined && title.totalSeasons !== undefined) {
    return word("seasons", { count: title.heldSeasons, total: title.totalSeasons });
  }
  if (mark !== "missing") return word(mark);
  return title.refused ? word("refused") : title.followedByOthers ? word("others") : "";
}

/** The line under a title, as the library writes it: its year or its date to come, and what it is. */
function line(title: ExploreTitle): string {
  const kind = i18next.t(title.kind === "movie" ? "common.film" : "common.series");
  const when = title.upcoming ? dateLabel(title.releaseDate) ?? i18next.t("screens.explore.undated") : title.year;
  return when === null ? kind : i18next.t("screens.library.rowLine", { year: when, kind });
}

/**
 * The tile.
 *
 * @param icons The application's icons.
 * @param title The title.
 * @param followed This account's follows.
 * @param role Whether the role is written under it.
 * @returns Its markup.
 */
export function titleTileMarkup(icons: EngineDrawing["icons"], title: ExploreTitle, followed: FollowedKeys, role: boolean): string {
  const mark = markOf(title, followed);
  const said = standing(title, mark);
  const counted = mark === "partial" && title.totalSeasons !== undefined ? `${title.heldSeasons ?? 0}/${title.totalSeasons}` : "…";
  return tileMarkup({
    title: title.title,
    subtitle: line(title),
    // WHAT NO BADGE SAYS stands before the role: refused, or followed by another.
    detail: [mark === "missing" ? said : "", role ? title.roles.join(", ") : ""].filter((one) => one !== "").join(" · "),
    artwork: posterArtwork(icons, title.poster, title.title, title.kind),
    badge: mark === "missing" ? null : {
      tone: TONES[mark], text: said,
      icon: mark === "held" ? svgIcon(icons.check, 3) : mark === "followed" ? svgIcon(BOOKMARK, 2) : mark === "partial" ? counted : "?",
    },
    // THE TAP'S VERB FIRST: the registry answers the first registered key in attribute order.
    attributes: {
      "data-mediasheet": title.title, ...sheetLinkAttributes(title.ids, title.kind),
      "data-mark": mark, "data-panel": mediumAddress(title.title, title),
    },
  });
}

/**
 * The card: the poster opens the sheet, all the rest the panel.
 *
 * @param icons The application's icons.
 * @param title The title.
 * @param followed This account's follows.
 * @param role Whether the role is written.
 * @returns Its markup.
 */
export function titleCardMarkup(icons: EngineDrawing["icons"], title: ExploreTitle, followed: FollowedKeys, role: boolean): string {
  const mark = markOf(title, followed);
  const said = standing(title, mark);
  return cardMarkup({
    title: title.title,
    attributes: { "data-mark": mark },
    side: {
      poster: posterArtworkMarkup(posterArtwork(icons, title.poster, title.title, title.kind)),
      attributes: {
        "aria-label": i18next.t("surfaces.card.sheetOf", { title: title.title }), "data-mediasheet": title.title,
        ...sheetLinkAttributes(title.ids, title.kind),
      },
    },
    body: { "data-panel": mediumAddress(title.title, title) },
    subtitle: line(title),
    caption: role && title.roles.length > 0 ? title.roles.join(", ") : undefined,
    chip: said === "" ? null : { tone: mark === "missing" ? "neutral" : TONES[mark], label: said },
  });
}
