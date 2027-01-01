// THE LIBRARY'S VERBS, declared to the tap registry.
//
// The lens, the filter pill and its category, the layout, the sort pill and its
// six ways, the search's clear cross, selection mode, a selection tap, and the
// removal of a selection and of one row. Each was a branch of the document's delegation.
//
// A ROW HANDS OVER ITS OWN IDENTITY. The swipe's `data-del` and the selection's
// `data-selected-title` name the title, and the row's `data-del-ref` /
// `data-selected-ref` carry the provider identity it was drawn with — what a
// removal is handed, because two media may share a title (« RoboCop » 1987 and
// 2014). A control that carries no identity removes nothing.
//
// A SELECTION TAP ANSWERS ON `data-selected-title`, NOT ON `data-tile`. The
// registry answers the first REGISTERED key in attribute order and stops the
// tap there, and a tile carries `data-tile` before `data-mediasheet`: a verb on
// `tile` would swallow every tap that opens a sheet. `data-selected-title` is
// drawn only in selection mode, so outside it a tile's tap still reaches the
// sheet, and `data-tile` stays the index the rules read.
//
// THE DECLARATION RUNS AT MODULE EVALUATION, named once in
// `app/panel-contributions.ts`.
import i18next from "i18next";
import { registerVerb } from "../../lib/verbs";
import { panel, replaceAddress, toast, redraw } from "../../lib/shell-doors";
import { store } from "../../lib/store-access";
import { openDeleteDialog, type Doomed } from "./delete-dialog";
import { refOfKey } from "../../lib/membership";
import { asMediaKind } from "../../lib/held-identity";
import { keyOf } from "./library-rows";
import { rowsBetween } from "./listing-order";
import { columnReversed, rememberSort } from "./sorting";
import { closeThenApply } from "../../ui/pill-select";

/** Starts the listing again from its top. */
function backToTheTop(): void {
  const port = document.getElementById("port");
  if (port !== null) port.scrollTop = 0;
}

/** The media ticked in selection mode, keyed by identity — a map the store holds and this file mutates in place. */
function ticked(): Map<string, Doomed> {
  return store.read().state.selected as Map<string, Doomed>;
}

/* A LENS OR A CATEGORY CHANGES THE LIST: it starts again from the first page,
   and the SELECTION STAYS. It is keyed by identity, so a tick cannot land on
   another medium, and a tick the listing now hides is still counted by the bar
   and named by the delete dialog. A lens is a setting of the page, so its
   address replaces the entry it is on. */
registerVerb("lens", (lens) => {
  store.write({ libLens: lens });
  backToTheTop();
  redraw();
  replaceAddress?.();
});
// THE ONE PILL (maquette-blocked § 1.9): the filter pill raises the categories;
// a choice closes the panel first, so the address the category writes replaces
// the page's own entry, never the panel's.
registerVerb("library-filter-pill", () => panel.produce("library-filter"));
registerVerb("cat", (category) => closeThenApply(() => {
  store.write({ libCat: category });
  backToTheTop();
  redraw();
  replaceAddress?.();
}));
registerVerb("lmode", (mode) => {
  store.write({ libMode: mode });
  redraw();
  // Written in the address like the lens: Retour from a sheet reads it there, and came back to the gallery.
  replaceAddress?.();
});

registerVerb("sort", () => panel.produce("sort"));
/** Puts the list in an order: the store, this device's memory and the address say it. */
function sortBy(key: string, reversed: boolean): void {
  store.write({ sortKey: key, sortReversed: reversed });
  rememberSort(key, reversed);
  redraw();
  replaceAddress?.();
}

// A COLUMN'S HEADER: its own arrow says the order, so no message does. Another order starts from its top.
registerVerb("sort-column", (key) => {
  sortBy(key, columnReversed(key, store.read().state));
  backToTheTop();
});
registerVerb("setsort", (key, element) => {
  const reversed = element.dataset.reversed === "1";
  closeThenApply(() => {
    sortBy(key, reversed);
    // THE WAY AS THE SENTENCE WRITES IT, from the catalogue: lower-casing the pill's label lower-cased
    // the alphabet's two letters with it. The message is about this list, and leaves when a sheet opens.
    const way = i18next.t(`verbs.library.sortedWays.${key}.${reversed ? "inverse" : "normal"}`);
    toast?.show({ message: i18next.t("verbs.library.sorted", { way }), passing: true });
  });
});

// THE SELECTION OUTLIVES THE QUESTION. Clearing the search widens what is on
// screen, and every tick taken under the narrower listing is drawn again.
registerVerb("clear-search", () => {
  store.write({ q: "" });
  redraw();
});

registerVerb("selmode", (value) => {
  store.write({ selMode: value === "1", selectedMedia: 0 });
  ticked().clear();
  redraw();
});

// THE MAP HOLDS IDENTITIES, so the dialog names what the reader ticked — never an
// index into a source array the listing may have reordered, nor a title two
// media may share.
registerVerb("delsel", (_value, element) => void openDeleteDialog([...ticked().values()], element));

/** The medium last ticked or unticked, which a range starts from. */
let lastTouched: string | null = null;

/**
 * Ticks every medium from the last one touched to one.
 *
 * A DELETION READS THESE TICKS, so a range crossing rows nobody has read yet ticks nothing and says why.
 *
 * @param key The medium the range reaches.
 * @returns Whether a range was asked for here; false where there is none to start from.
 */
function tickRange(key: string): boolean {
  const selection = ticked();
  const rows = lastTouched === null || selection.size === 0 ? null : rowsBetween(lastTouched, key);
  if (rows === null) return false;
  if (rows === "unread") {
    toast?.show({ message: i18next.t("verbs.library.rangeUnread") });
    return true;
  }
  for (const row of rows) {
    const own = keyOf(row);
    const ref = refOfKey(own);
    if (own !== undefined && ref !== null) selection.set(own, { title: row.title, ref, kind: asMediaKind(row.kind) ?? undefined });
  }
  store.write({ selectedMedia: selection.size });
  return true;
}

/**
 * Ticks the medium a control names, or takes its tick off; with the Shift key, every medium up to it.
 *
 * @param title Its title, which the dialog says.
 * @param element The control, carrying its identity and its kind.
 * @param reach Whether the Shift key was held.
 * @returns Whether it is ticked now; null where the control names no medium.
 */
function toggleTick(title: string, element: HTMLElement, reach: boolean): boolean | null {
  const key = element.dataset.selectedRef;
  const ref = refOfKey(key);
  if (key === undefined || ref === null) return null;
  const selection = ticked();
  if (reach && tickRange(key)) return selection.has(key);
  lastTouched = key;
  if (selection.has(key)) selection.delete(key);
  else selection.set(key, { title, ref, kind: asMediaKind(element.dataset.kind) ?? undefined });
  store.write({ selectedMedia: selection.size });
  return selection.has(key);
}

/* THE BAR COUNTS MEDIA, as the dialog does: one identity is one medium, however
   many folders hold it. Written rather than touched: a write bumps the store too, which is what
   tells the components the selection changed. */
registerVerb("selected-title", (title, element, reach) => {
  if (!store.read().state.selMode) return;
  const now = toggleTick(title, element, reach);
  if (now !== null) element.setAttribute("aria-pressed", String(now));
});

/* THE TABLE'S TICK NEEDS NO MODE FIRST: its box is always there, so the first one ticked opens the selection and the
   last one taken off closes it. */
registerVerb("tick", (title, element, reach) => {
  const now = toggleTick(title, element, reach);
  if (now === null) return;
  store.write({ selMode: ticked().size > 0 });
  element.setAttribute("aria-checked", String(now));
});

registerVerb("del", (title, element) => {
  const ref = refOfKey(element.dataset.delRef);
  // SAID, NEVER SILENT (row 718): no surface draws the act without the reference it sends, so a tap reaching here
  // without one says why nothing opens rather than leaving the reader before a control that did nothing.
  if (ref === null) return void toast?.show({ message: i18next.t("verbs.library.deleteUnidentified", { title }) });
  panel.close();
  // THE KIND THE ROW OR THE SHEET WAS DRAWN WITH: a film and a show can share a number (row 533).
  void openDeleteDialog([{ title, ref, kind: asMediaKind(element.dataset.delKind) ?? undefined }], element);
});
