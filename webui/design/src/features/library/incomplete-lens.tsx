// The « Incomplets » lens: what is owned and not whole, as tiles or as cards.
// It reads its own resource; the other two lenses draw the listing.
import i18next from "i18next";
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { type IncompleteShow } from "./types";
import { useUiState } from "../../lib/store-access";
import { body, emptyNote, posterGrid, section, cardColumns } from "../../ui/variants";
import { useLibraryCategories } from "./queries";
import { incompleteShown } from "./category-filter";
import { posterArtwork, useEngineDrawing } from "../../lib/engine-drawing";
import { libraryCardMarkup } from "./card-markup";
import { tileMarkup } from "../../ui/tile";
import { Markup } from "../../ui/markup";
import { Skeletons, SurfaceError } from "../../ui/state-surfaces";
import { sheetLinkAttributes } from "../../lib/held-identity";
import { mediumAddress } from "../../lib/medium-address";
import { heldAndComing, onItsWaySaid, seasonStanding } from "../../lib/season-standing";

/**
 * The line under an incomplete show's title: its year, then what it is missing.
 *
 * A SHOW WHOSE YEAR NOTHING STATES is served `year: null` (the contract allows
 * it): its line says what it is missing and nothing else — never « null · ».
 *
 * @param show The incomplete show.
 * @returns The line, in the interface's words.
 */
export function incompleteLine(show: IncompleteShow): string {
  // WHAT COMES IS NOT MISSING: the fraction says it, and with nothing else lacking the line is the year alone.
  const count = seasonStanding({ aired: show.aired, held: show.owned, onItsWay: show.onItsWay }).missing;
  if (count === 0) return show.year === null ? "" : String(show.year);
  const many = count > 1 ? "Many" : "One";
  return show.year === null
    ? i18next.t(`screens.library.incompleteSubNoYear${many}`, { count })
    : i18next.t(`screens.library.incompleteSub${many}`, { year: show.year, count });
}

/** The pill that keeps every category. */
const EVERY_CATEGORY = "all";

/**
 * What the lens says when it lists nothing.
 *
 * « TOUT » IS NO PLACE: « Aucun média incomplet dans tout. » named the pill as a category
 * (the rehearsal's screen reading, finding 13). Under it the sentence names none.
 *
 * @param category The category pill in force, or undefined when none is known.
 * @returns The sentence.
 */
export function emptyIncompleteLead(category: { id: string; label: string } | undefined): string {
  if (category?.id === EVERY_CATEGORY) return i18next.t("screens.library.emptyIncompleteEvery");
  return i18next.t("screens.library.emptyIncompleteLead", {
    category: category === undefined
      ? i18next.t("screens.library.emptyCategoryFallback")
      : i18next.t("screens.library.categoryNamed", { label: category.label }),
  });
}

/**
 * What an incomplete show holds over what aired: « 1/4 », or the held count in words where nothing is counted as
 * aired — never a fraction over zero (row 628).
 *
 * @param show The incomplete show.
 * @returns The fraction, or the held count in words.
 */
export function incompleteFraction(show: IncompleteShow): string {
  return heldAndComing(show.owned, show.aired, show.onItsWay, show.onlyAsked);
}

export function IncompleteLens({ rows, failed = false, failure, onRetry }: {
  /**
   * What is owned and not whole. It is READ BY THE PAGE, not here, and that is
   * the whole of this prop's reason: a hook moved into a component the page
   * mounts only on this lens is a read that starts when the lens is ENTERED,
   * and the lens then paints its count line over an empty body until it lands.
   * Where the read lives is a behaviour, and a cut is not where a behaviour
   * changes. Undefined while nothing has answered: an unread list is not an empty one.
   */
  rows: IncompleteShow[] | undefined;
  /** Whether that read failed. */
  failed?: boolean;
  /** What it was refused with, whose reason the reader is told. */
  failure?: unknown;
  /** Asks for the list again. */
  onRetry?: () => void;
}): ReactElement {
  const state = useUiState();
  const { t } = useTranslation();
  const reference = useEngineDrawing();
  const { data: CATS = [] } = useLibraryCategories();
  const category = CATS.find((entry) => entry.id === state.libCat);
  // THE SAME REMEMBERED PILL AS THE LISTING'S, AND THE SAME SEARCH (B-688): what
  // they keep is counted by the head from the same function, so the pill's
  // figure is the rows drawn.
  const INCOMPLETE = incompleteShown(rows ?? [], category, String(state.q ?? ""));
  return (
    <div className={body()} data-part="surface/body">
      {rows === undefined && failed ? (
        <SurfaceError subject={t("screens.library.errorSubject")} failure={failure ?? undefined} onRetry={onRetry} />
      ) : rows === undefined ? (
        state.libMode === "grid"
          ? <div className={posterGrid()} data-part="grid"><Skeletons count={9} shape="tile" /></div>
          : <div className={`${section()} ${cardColumns()}`} data-part="section"><Skeletons count={5} shape="card" /></div>
      ) : INCOMPLETE.length === 0 ? (
        <div className={emptyNote()} data-part="empty-state">
          <b>{emptyIncompleteLead(category)}</b>
          {t("screens.library.emptyIncompleteBody")}
        </div>
      ) : state.libMode === "grid" ? (
        <Markup
          className={posterGrid()} data-part="grid"
          html={INCOMPLETE.map((show: IncompleteShow) =>
              tileMarkup({
                title: show.title,
                subtitle: show.aired > 0
                  ? [t("screens.library.incompleteEpisodes", { owned: show.owned, all: show.aired }), onItsWaySaid(show.onItsWay, show.onlyAsked)]
                    .filter((part) => part !== null).join(" · ")
                  : incompleteFraction(show),
                artwork: posterArtwork(reference.icons, show.poster, show.title),
                // The sheet first: the registry answers the first registered
                // key in attribute order, and a tap opens the medium while the
                // long press opens its panel.
                attributes: {
                  "data-mediasheet": show.title, ...sheetLinkAttributes(show.ids, show.kind),
                  "data-panel": mediumAddress(show.title, show),
                },
              }),
            ).join("")}
        />
      ) : (
        <Markup
          className={`${section()} ${cardColumns()}`} data-part="section"
          html={INCOMPLETE.map((show: IncompleteShow) =>
              libraryCardMarkup({
                title: show.title,
                secondaryLine: incompleteLine(show),
                f: incompleteFraction(show),
                chip: { tone: "warning", text: t("screens.library.incompleteChip") },
                poster: show.poster,
                ids: show.ids,
                kind: show.kind,
                year: show.year,
              }),
            ).join("")}
        />
      )}
    </div>
  );
}
