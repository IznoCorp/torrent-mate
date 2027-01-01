// The head of the library page: the three lenses, the search field with its
// own native handler, the filter pill and the sort pill, and the list/grid
// switch.
//
// THE ONE PILL OF EVERY LIST (`ui/pill-select.tsx`, maquette-blocked DECIDED 1,
// § 1.9): the row of category pills became ONE filter pill whose panel lists
// the categories with their counts, and the count line's sort control became
// the sort pill beside it, its six ways unchanged. Both stay remembered as they
// were — the category in the store and the address, the sort in the store.
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { redraw } from "../../lib/shell-doors";
import { useLibraryCategories, useLibraryIncomplete, useLibraryListing } from "./queries";
import type { LibraryCategory } from "./types";
import { useUiState, writeUiState } from "../../lib/store-access";
import { Tabs } from "../../ui/tabs";
import { ListZone } from "../../ui/list-zone";
import { PillSelect } from "../../ui/pill-select";
import { categoryCount } from "./category-filter";
import { listingOrder, SORT_KEYS, sortWays } from "./sorting";
import { readsTheMocksSample } from "../../lib/mock-sample";

// The three lenses, in the order the tab bar draws them.
//
// THE COUNT ON « Incomplets » IS NOT DERIVED FROM THE ROWS THE LENS DRAWS, and
// it cannot be here: the seed holds twelve incomplete series where this figure
// claims forty-seven, and forty-seven is neither their number nor the sum of
// anything about them (they are short 226 episodes between them). It is the
// library's own figure, hard-coded as the legacy hard-coded it, standing over a
// fixture that seeds a sample of the shows it counts.
//
// WHICH MAKES IT A DEMAND ON THE BACKEND, not a number to correct here. The
// count and the rows must come from ONE read, or the interface goes on printing
// a total no reader can reconcile with the list under it — and correcting the
// literal to twelve would only make the maquette agree with its own fixture
// while saying nothing true about a library of 1 861 titles.
//
// THE MOCKS' SAMPLE ONLY: a server answers the whole of its incomplete shows, so
// there the count is the number of rows it answered.
const SAMPLE_INCOMPLETE_COUNT = 47;

/**
 * What « Incomplets » counts.
 *
 * @param answered How many shows the lens' read answered.
 * @returns The maquette's figure on the mocks' sample, the answer's otherwise.
 */
export function incompleteCount(answered: number): number {
  return readsTheMocksSample() ? SAMPLE_INCOMPLETE_COUNT : answered;
}

/**
 * The filter pill: the category in force, and what it counts on the lens.
 *
 * @param props.category The category in force, once the categories are read.
 * @param props.count What it counts on the lens.
 * @returns The pill.
 */
function FilterPill({ category, count }: { category: LibraryCategory | undefined; count: number | undefined }): ReactElement {
  return (
    <PillSelect
      label={category?.label ?? ""}
      count={count}
      pressed={category !== undefined && category.includes !== null}
      attributes={{ "data-library-filter-pill": "" }}
    />
  );
}

/**
 * The filter pill on « Récents »: it counts the rows the lens holds in its
 * category, never the library. It reads the lens' own listing (the same key,
 * so the same cached answer the list draws), and it is a component of its own
 * so the read exists only while « Récents » is drawn.
 *
 * @param props.category The category in force.
 * @returns The pill.
 */
function RecentFilterPill({ category }: { category: LibraryCategory | undefined }): ReactElement {
  const state = useUiState();
  const order = listingOrder(state);
  const recent = useLibraryListing(String(state.q ?? ""), "", order.sort, order.reversed);
  // NO COUNT BEFORE THE LENS IS READ: a zero there says the library holds nothing.
  const rows = recent.data?.pages.flatMap((page) => page.items);
  return <FilterPill category={category} count={category && rows && categoryCount(category, "rec", [], rows, String(state.q ?? ""))} />;
}

/**
 * The filter pill on « Médias »: the category's own count, and under a search what the list shows of it.
 *
 * The search is the server's, so its figure is the listing's own answer (the same key, the same cached read).
 *
 * @param props.category The category in force.
 * @returns The pill.
 */
function MediaFilterPill({ category }: { category: LibraryCategory | undefined }): ReactElement {
  const state = useUiState();
  const order = listingOrder(state);
  const listing = useLibraryListing(String(state.q ?? ""), String(state.libCat ?? ""), order.sort, order.reversed);
  const searched = String(state.q ?? "").trim() !== "";
  return <FilterPill category={category} count={searched ? listing.data?.pages[0]?.total : category?.count} />;
}

export function LibraryHead(): ReactElement {
  const state = useUiState();
  const { t } = useTranslation();
  const { data: CATS = [] } = useLibraryCategories();
  // The page's own read of « Incomplets », shared by the query cache: the same
  // answer the lens draws, never a second one.
  const { data: incomplete } = useLibraryIncomplete();
  const lenses = [
    { id: "cat", label: t("screens.library.lensMedia") },
    { id: "rec", label: t("screens.library.lensRecent") },
    { id: "inc", label: t("screens.library.lensIncomplete"), count: incomplete && incompleteCount(incomplete.length) },
  ];
  const category = CATS.find((entry) => entry.id === state.libCat);
  const lens = String(state.libLens);
  return (
    <>
      <Tabs tabs={lenses} selected={String(state.libLens)} attribute="data-lens" />
      <ListZone
        search={{
          id: "libq", value: String(state.q ?? ""), label: t("screens.library.searchLabel"),
          placeholder: t("screens.library.searchPlaceholder"), clearLabel: t("screens.library.clearLabel"),
          clear: { "data-clear-search": "" },
          // THE SELECTION STAYS, and ONLY THE QUERY is written. Searching narrows what is on screen, and a tick it
          // hides is still counted by the bar and named by the delete dialog; the query KEY carries the search, so
          // typing asks a different question, which has its own pages and its own error.
          onSearch: (value) => {
            writeUiState({ q: value });
            redraw();
          },
        }}
        modes={[
          { mode: "list", icon: "list", label: t("screens.library.listLabel"), attributes: { "data-lmode": "list" } },
          { mode: "grid", icon: "grid", label: t("screens.library.gridLabel"), attributes: { "data-lmode": "grid" } },
        ]}
        mode={String(state.libMode)}
      >
        {state.libLens === "rec" ? (
          <RecentFilterPill category={category} />
        ) : lens === "inc" ? (
          // IT WAITS FOR THE LENS' ROWS, which it counts.
          <FilterPill category={category} count={category && incomplete && categoryCount(category, lens, incomplete, [], String(state.q ?? ""))} />
        ) : (
          <MediaFilterPill category={category} />
        )}
        {/* THE SORT WHERE IT SORTED: « Médias », as the count line's control
            did — the six ways of `sorting.ts`, the one in force said. */}
        {state.libLens === "cat" ? (
          <PillSelect
            label={sortWays()[String(state.sortKey)]?.[state.sortReversed ? "inverse" : "normal"] ?? ""}
            pressed={state.sortKey !== SORT_KEYS[0] || Boolean(state.sortReversed)}
            attributes={{ "data-sort": "" }}
          />
        ) : null}
      </ListZone>
    </>
  );
}
