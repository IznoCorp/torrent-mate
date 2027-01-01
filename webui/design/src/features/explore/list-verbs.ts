// THE PILLS OF AN EXPLORATION PAGE: the panels they raise, and the choices made there.
//
// THE ONE PILL OF EVERY LIST (`ui/pill-select.tsx`). The choice is written on the page's own address, so that « Retour »
// from a sheet gives the list back.
import i18next from "i18next";

import { today } from "../../lib/clock";
import { panel } from "../../lib/shell-doors";
import { registerVerb } from "../../lib/verbs";
import { CHOICES_STAND, registerProducer, type Choice, type PanelDescriptor } from "../../ui/panel/contract";
import { choiceGroupsDescriptor, choicesDescriptor, closeThenApply } from "../../ui/pill-select";
import { listOnScreen, type ListPage } from "./list-page";
import { SORTS, sortWord, type Sort } from "./order";
import type { Only } from "./shape";
import type { Job, Kind } from "./types";
import { changed, type ExploreView } from "./view";

/** The oldest year offered. */
const OLDEST = 1920;
const word = (key: string, values: Record<string, unknown> = {}): string => i18next.t(`screens.explore.${key}`, values);

/**
 * One answer: its words, what it would keep, and what it writes.
 *
 * @param page The list on screen.
 * @param text Its words.
 * @param change What it changes of the view.
 * @param value What its tap carries.
 * @param checked Whether it is the one in force.
 * @param counted Whether the list read can count it: not one the server has to be asked for.
 * @returns The choice.
 */
function answer(page: ListPage, text: string, change: Partial<ExploreView>, value: string, checked: boolean, counted = false): Choice {
  const count = counted ? page.count?.(changed(page.view, change)) : undefined;
  return {
    text, checked, target: { "explore-filter": value }, ...(count === undefined ? {} : { hint: word("count", { count }) }),
  };
}

/** The filter panel: every question this list may be asked. */
export function filterPanel(): PanelDescriptor | null {
  const page = listOnScreen();
  if (page === null) return null;
  const { view, jobs } = page;
  const only = view.only ?? "all";
  return choiceGroupsDescriptor(word("filterTitle"), word("filterMeta"), [
    {
      label: word("ask.kind"),
      choices: page.kinds.length < 2 ? [] : ([undefined, ...page.kinds]).map((kind) =>
        answer(page, word(`kind.${kind ?? "all"}`), { kind }, `kind:${kind ?? ""}`, view.kind === kind, true)),
    },
    {
      label: word("ask.only"),
      choices: !page.possession ? [] : (["all", "missing", "held"] as const).map((one) =>
        answer(page, word(`only.${one}`), { only: one }, `only:${one}`, only === one, true)),
    },
    {
      label: word("ask.job"),
      choices: (jobs?.offered ?? []).map((job) =>
        answer(page, word(`job.${job}`), { job }, `job:${job}`, (view.job ?? jobs?.opening) === job)),
    },
    {
      label: word("ask.year"),
      choices: !page.years ? [] : [
        answer(page, word("allYears"), { year: undefined }, "year:", view.year === undefined),
        ...(view.year === undefined ? [] : [answer(page, String(view.year), {}, `year:${view.year}`, true)]),
        { text: word("pickYear"), checked: false, target: { "explore-years": "" } },
      ],
    },
    {
      label: word("ask.all"),
      choices: !page.width ? [] : [false, true].map((all) =>
        answer(page, word(`width.${all ? "all" : "known"}`), { all }, `all:${all ? "1" : ""}`, (view.all === true) === all)),
    },
  ]);
}

/** The years, newest first. */
function yearsPanel(): PanelDescriptor | null {
  const page = listOnScreen();
  if (page === null) return null;
  const latest = Number(today().slice(0, 4));
  return choicesDescriptor(word("year"), word("yearsMeta"), [
    answer(page, word("allYears"), { year: undefined }, "year:", page.view.year === undefined),
    ...Array.from({ length: latest - OLDEST + 1 }, (_, back) => latest - back).map((year) =>
      answer(page, String(year), { year }, `year:${year}`, page.view.year === year)),
  ]);
}

/** The sort panel. */
function sortPanel(): PanelDescriptor | null {
  const page = listOnScreen();
  if (page === null) return null;
  return choicesDescriptor(word("sortTitle"), word("sortMeta"), SORTS.filter((sort) => !page.ahead || sort !== "oldest").map((sort) => ({
    text: word(sortWord(sort, page.ahead)), checked: (page.view.sort ?? "newest") === sort, target: { "explore-sort": sort },
  })));
}

registerProducer("explore-filter", { produce: filterPanel, followsEvents: false, because: CHOICES_STAND });
registerProducer("explore-years", { produce: yearsPanel, followsEvents: false, because: CHOICES_STAND });
registerProducer("explore-sort", { produce: sortPanel, followsEvents: false, because: CHOICES_STAND });

/**
 * Writes a change of the view on the address, the list drawn again from its top.
 *
 * @param change What changes.
 */
function apply(change: Partial<ExploreView>): void {
  const page = listOnScreen();
  if (page === null) return;
  document.querySelector('[data-part="screen"][data-open] [data-part="viewport"]')?.scrollTo?.(0, 0);
  page.onView(changed(page.view, change));
}

/**
 * What a filter's answer changes.
 *
 * @param value `<field>:<answer>`, an empty answer taking the field off.
 * @returns The change.
 */
export function filterChange(value: string): Partial<ExploreView> {
  const [field, said] = value.split(":");
  if (field === "kind") return { kind: (said || undefined) as Kind | undefined };
  if (field === "only") return { only: said as Only };
  if (field === "job") return { job: said === listOnScreen()?.jobs?.opening ? undefined : said as Job };
  if (field === "year") return { year: Number(said) || undefined };
  return { all: said !== "" };
}

registerVerb("explore-filter-pill", () => panel.produce("explore-filter"));
registerVerb("explore-years", () => panel.produce("explore-years"));
registerVerb("explore-sort-pill", () => panel.produce("explore-sort"));
registerVerb("explore-filter", (value) => closeThenApply(() => apply(filterChange(value))));
registerVerb("explore-sort", (sort) => closeThenApply(() => apply({ sort: sort === "newest" ? undefined : sort as Sort })));
registerVerb("explore-mode", (mode) => apply({ mode: mode === "list" ? "list" : undefined }));
registerVerb("explore-clear", () => apply({ q: undefined }));
