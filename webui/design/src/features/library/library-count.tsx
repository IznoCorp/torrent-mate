// The count line's own sentence. The sort control it carried is the sort pill
// now, in the filter zone (maquette-blocked § 1.9).
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { useLibraryCategories, useLibraryListing } from "./queries";
import { useDesktop } from "../../lib/desktop";
import { useReached } from "./listing-reach";
import { useUiState } from "../../lib/store-access";
import { countLineAction } from "../../ui/variants";

// The count line's own sentence: how many of how many, or how many results for
// what was typed. The category qualifies both, and « Tout » qualifies neither
// — it is the whole library, not a filter on it.
/**
 * « Sélectionner », beside the count — absent once the listing has answered with no title.
 *
 * ANSWERED, never merely « no rows yet »: a read still in flight would take the button away and
 * hand it back on every question asked.
 *
 * @returns The button, or nothing over an empty answer.
 */
export function SelectAction(): ReactElement | null {
  const state = useUiState();
  const { t } = useTranslation();
  const listing = useLibraryListing(
    String(state.q ?? ""),
    String(state.libCat ?? ""),
    String(state.sortKey ?? ""),
    Boolean(state.sortReversed),
  );
  const table = useDesktop() && state.libMode !== "grid";
  // THE TABLE'S TICKS ARE ALWAYS THERE: a button that gives them would do nothing.
  if (table || listing.data?.pages.every((page) => page.items.length === 0)) return null;
  return (
    <button className={countLineAction()} data-selmode="1">
      {t("screens.library.select")}
    </button>
  );
}

export function CountLine(): ReactElement {
  const state = useUiState();
  const { t } = useTranslation();
  const { data: CATS = [] } = useLibraryCategories();
  // FROM THE SAME QUERY THE LIST READS, so the two cannot disagree about how
  // many rows are on screen — §13's « une seule dérivation par question »,
  // which two independent counts is the standing way to break.
  const listing = useLibraryListing(
    String(state.q ?? ""),
    String(state.libCat ?? ""),
    String(state.sortKey ?? ""),
    Boolean(state.sortReversed),
  );
  const total = listing.data?.pages[0]?.total ?? 0;
  // ONCE A LANDMARK WAS REACHED THE LIST IS DRAWN WHOLE: what is shown is every row the question matches.
  const reached = useReached({
    query: String(state.q ?? ""), category: String(state.libCat ?? ""), sort: String(state.sortKey ?? ""),
    reversed: Boolean(state.sortReversed),
  });
  const shown = reached ? listing.data?.pages[0]?.matching ?? 0 : (listing.data?.pages ?? []).reduce(
    (count, page) => count + page.items.length, 0);
  const category = CATS.find((entry) => entry.id === state.libCat);
  // THE LIBRARY'S OWN TOTAL, SERVED. It was written here as the literal 1861,
  // three lines under a comment saying the count comes « from the same query
  // the list reads, so the two cannot disagree » — while the query answered
  // that very number and the screen printed a constant instead. Change the
  // seed and the screen went on saying 1861.
  const universe = category && category.includes ? category.count : total;
  const suffix =
    category && category.includes
      ? t("screens.library.countCategory", { category: category.label })
      : "";
  const query = (state.q as string).trim();
  // NO COUNT OF A LIBRARY THAT WAS NOT READ (row 651): a first read still out, or refused, has no
  // figure to state, and « 0 sur 0 » is a figure. The list under it says which of the two it is.
  // ITS LINE KEEPS ITS ROOM MEANWHILE: empty, it was 14 px lower and pushed the list down when the figure came.
  if (listing.data === undefined) return <span id="libcount">{"\u00a0"}</span>;
  return (
    <span id="libcount">
      {query === "" ? (
        <>
          <b>{shown}</b>
          {t("screens.library.countShown", { count: shown })}
          <b>{universe}</b>
          {suffix}
        </>
      ) : (
        <>
          <b>{total}</b>
          {t(
            total > 1
              ? "screens.library.countResultMany"
              : "screens.library.countResultOne",
            { query: state.q as string },
          )}
          {suffix}
        </>
      )}
    </span>
  );
}
