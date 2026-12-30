// The Médiathèque's filter panel — what a tap on the filter pill raises.
//
// THE ONE PILL OF EVERY LIST (`ui/pill-select.tsx`, maquette-blocked DECIDED 1,
// § 1.9): the row of category pills became one pill, and its panel offers
// every category in the order they are served, each with what it counts on the
// lens in force (`categoryCount`, the pill's own derivation).
//
// THE CATEGORY STAYS WHERE IT WAS KEPT: the store and the address (`cat`), the
// choice answered by the category verb.
import i18next from "i18next";
import { store } from "../../lib/store-access";
import { CHOICES_STAND, registerProducer, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { choicesDescriptor } from "../../ui/pill-select";
import { categoryCount } from "./category-filter";
import { libraryCategoriesQuery, libraryIncompleteQuery, type LibraryPage } from "./queries";
import { lensesOf, type LeafCategory } from "./lenses";
import { listingOrder } from "./sorting";
import type { IncompleteShow } from "./types";
import { LIBRARY_ITEMS_KEY } from "../../lib/query-keys";

/**
 * Builds the filter panel's descriptor.
 *
 * @param _subject Unused: the panel has one subject, the page's category.
 * @param cache What the query cache holds.
 * @returns The descriptor, or null while the categories have not landed.
 */
function filterPanel(_subject: string, cache: PanelCache): PanelDescriptor | null {
  const leaves = cache.held<LeafCategory[]>(libraryCategoriesQuery.queryKey);
  if (leaves === undefined) return null;
  const categories = lensesOf(leaves);
  const { libLens, libCat, q } = store.read().state;
  const order = listingOrder(store.read().state);
  const incomplete = cache.held<IncompleteShow[]>(libraryIncompleteQuery.queryKey);
  // « Récents »' rows: the listing that lens draws, under the key it reads.
  const recent = cache.held<{ pages: LibraryPage[] }>(
    [...LIBRARY_ITEMS_KEY, String(q ?? ""), "", order.sort, order.reversed],
  )?.pages.flatMap((page) => page.items);
  // NO COUNT OF A LENS THAT IS NOT READ, as on its pill. A SEARCH ON « Médias » is counted by the server for the
  // category in force alone: the others' own counts, the search ignored, are not what a choice would show.
  const lens = String(libLens);
  const isRead = lens === "inc" ? incomplete !== undefined : lens === "rec" ? recent !== undefined : String(q ?? "").trim() === "";
  return choicesDescriptor(
    i18next.t("screens.library.filterTitle"),
    i18next.t("screens.library.filterMeta"),
    categories.map((category) => ({
      text: category.label,
      hint: isRead ? i18next.t("screens.library.filterCount", {
        count: categoryCount(category, lens, incomplete ?? [], recent ?? [], String(q ?? "")),
      }) : undefined,
      checked: libCat === category.id,
      target: { cat: category.id },
    })),
  );
}

registerProducer("library-filter", {
  followsEvents: false, because: CHOICES_STAND,
  produce: filterPanel,
  needs: [
    libraryCategoriesQuery,
    libraryIncompleteQuery,
  ],
});
