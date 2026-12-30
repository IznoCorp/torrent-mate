// « À traiter »'s filter pill and sort pill (DECIDED 1 of maquette-blocked), in the
// zone every tab draws (`acquisition-zone.tsx`).
//
// THE ONE PILL OF EVERY LIST (`ui/pill-select.tsx`), fed the cause in force and
// the cards it keeps, and beside it the sort in force. Both are REMEMBERED on
// this device, as the operator asked (« retenue comme le filtre »): the store
// holds the choice once made, the device's memory what was chosen last.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { tabMemory } from "../../lib/tab-memory";
import { TODO_FILTERS, TODO_SORTS, type TodoFilter, type TodoSort } from "./todo-order";
import { useUiState } from "../../lib/store-access";
import { AcquisitionZone } from "./acquisition-zone";

/** The store key « À traiter »'s search is kept under. */
export const TODO_SEARCH_KEY = "todoSearch";

/** The device's memory of the filter and of the sort. */
// A KEY OF ITS OWN since the list opens on what the account can do: « Tout » kept under the former one was the default.
const FIRST_VIEW: TodoFilter = "yours";
export const FILTER_MEMORY = tabMemory("todo-view", FIRST_VIEW, new Set(TODO_FILTERS));
export const SORT_MEMORY = tabMemory("todo-sort", "urgency", new Set(TODO_SORTS));

/**
 * The filter in force: the one chosen in this document, else the one this
 * device remembers.
 *
 * @param state The interface's state.
 * @returns The filter.
 */
export function todoFilterInForce(state: Record<string, unknown>): TodoFilter {
  const chosen = state.todoFilter;
  return (typeof chosen === "string" && (TODO_FILTERS as readonly string[]).includes(chosen)
    ? chosen : FILTER_MEMORY.remembered()) as TodoFilter;
}

/**
 * The sort in force, read the way the filter is.
 *
 * @param state The interface's state.
 * @returns The sort.
 */
export function todoSortInForce(state: Record<string, unknown>): TodoSort {
  const chosen = state.todoSort;
  return (typeof chosen === "string" && (TODO_SORTS as readonly string[]).includes(chosen)
    ? chosen : SORT_MEMORY.remembered()) as TodoSort;
}

/**
 * The zone, fed the cause in force and the sort in force.
 *
 * @param props.shown How many cards the filter keeps, or nothing while the list is not drawn.
 * @param props.yours How many of them the account can do something of; « Tout » says it where it is not all.
 * @returns The zone.
 */
export function TodoPills({ shown, yours }: { shown?: number; yours?: number }): ReactElement {
  const { t } = useTranslation();
  const state = useUiState();
  const filter = todoFilterInForce(state);
  const sort = todoSortInForce(state);
  // « TOUT » COUNTS MORE THAN THE BADGE where others' cards are read: its words give the badge's figure too.
  const part = filter === "all" && yours !== undefined && yours !== shown;
  return (
    <AcquisitionZone
      searchKey={TODO_SEARCH_KEY}
      searchId="todoq"
      searchLabel={t("screens.acquisition.todoSearchLabel")}
      filter={{
        label: part ? t("screens.acquisition.todoFilterAllOf", { count: yours }) : t(`screens.acquisition.todoFilter.${filter}`),
        count: shown,
        pressed: filter !== FIRST_VIEW,
        attributes: { "data-todo-filter-pill": "" },
      }}
      sort={{
        label: t(`screens.acquisition.todoSort.${sort}`),
        pressed: sort !== "urgency",
        attributes: { "data-todo-sort-pill": "" },
      }}
      modes={false}
    />
  );
}
