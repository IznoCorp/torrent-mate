// Which of a lens' rows a category pill keeps — « Incomplets »' and « Récents »'.
import { searched } from "../../lib/title-search";
import type { LibraryCategory } from "./types";

/**
 * The rows a category holds: every one for « Tout », which is the whole
 * library and no filter on it; the ones stored under an engine category the
 * pill stands for otherwise. One function for the rows a lens draws and the
 * count its pill prints, so the figure is the rows drawn.
 *
 * @param rows The lens' rows, as it reads them.
 * @param category The category pill, or undefined when none is known.
 * @returns The rows the pill keeps.
 */
export function rowsIn<Row extends { category: string }>(rows: readonly Row[], category: LibraryCategory | undefined): Row[] {
  const engineCategories = category?.includes;
  return engineCategories ? rows.filter((row) => engineCategories.includes(row.category)) : [...rows];
}

/**
 * Whether « Médias » is asked for the whole library: no search, no category. What is counted over the whole of it,
 * folders with no identity or several of one, is drawn only then.
 *
 * @param state The interface's state.
 * @returns True when nothing narrows it.
 */
export function isWholeLibrary(state: Record<string, unknown>): boolean {
  return String(state.q ?? "") === "" && ["", "all"].includes(String(state.libCat ?? ""));
}

/**
 * The rows « Incomplets » shows: the category pill's, narrowed by the search.
 *
 * THE FIELD THE PAGE DRAWS ACTS ON EVERY LENS (B-688). The lens drew the search
 * field and never read it, so a title typed there left every incomplete series
 * on screen. It answers by the rule the listing's read does (`lib/title-search.ts`),
 * the best answers first, and the pill and its panel count the same rows.
 *
 * @param rows The incomplete series, as the lens reads them.
 * @param category The category pill, or undefined when none is known.
 * @param query What the search field holds.
 * @returns The rows the lens draws.
 */
export function incompleteShown<Row extends { title: string; category: string }>(
  rows: readonly Row[], category: LibraryCategory | undefined, query: string,
): Row[] {
  return searched(rowsIn(rows, category), (row) => [row.title], query);
}

/**
 * What the line over « Incomplets »' list counts: the rows drawn under it.
 *
 * THE LINE HEADS THE LIST, SO IT COUNTS THE LIST (row 786 j). It printed the lens' whole count over a search that
 * kept nothing — « Séries incomplètes 120 » above the pill's « Tout 0 » and an empty list. Narrowed by the pill or
 * by the search it counts what they keep, the pill's own derivation; with every row drawn it is the lens' count.
 *
 * @param rows The incomplete series, as the lens reads them.
 * @param category The category pill, or undefined when none is known.
 * @param query What the search field holds.
 * @param whole What the lens counts when it draws every row it read.
 * @returns The count the line prints.
 */
export function incompleteListed(
  rows: readonly { title: string; category: string }[], category: LibraryCategory | undefined, query: string, whole: number,
): number {
  const shown = incompleteShown(rows, category, query).length;
  return shown === rows.length ? whole : shown;
}

/**
 * What a category counts on a lens — ONE derivation, read by the filter pill
 * and by its panel (§13). EVERY LENS IS FILTERED BY THE SAME PILL, and the
 * category is the same remembered one: « Médias » prints the library's counts;
 * « Incomplets » counts the rows it draws — a « Films » on « Incomplets » reads 0,
 * and the lens says why. « Récents » is the same library in another order, so it
 * counts as « Médias » does: its rows are read a page at a time, and counting
 * those held said 24 beside « Médias » 26. Under a search it counts the rows held.
 *
 * @param category The category.
 * @param lens The lens in force: `cat`, `rec` or `inc`.
 * @param incomplete « Incomplets »' rows, as the lens reads them.
 * @param recent « Récents »' rows, as the lens reads them — already searched,
 *     since the listing's read carries the query.
 * @param query What the search field holds, which « Incomplets » applies itself.
 * @returns The count.
 */
export function categoryCount(
  category: LibraryCategory,
  lens: string,
  incomplete: readonly { title: string; category: string }[],
  recent: readonly { category: string }[],
  query: string,
): number {
  if (lens === "inc") return incompleteShown(incomplete, category, query).length;
  if (lens === "rec" && query.trim() !== "") return rowsIn(recent, category).length;
  return category.count;
}
