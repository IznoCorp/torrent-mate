// What a person had set on the page, brought back by the reload an update makes.
//
// A TAB UPDATES ITSELF AT A CALM MOMENT, and a filter typed then left is one: « Ca » typed in « Filtrer par nom » and
// the keyboard closed, the page came back a second later with the whole list. The sort, the filters and the tabs
// survive, in the device's memory or the address; the words typed, the display chosen and THE PLACE A LIST WAS READ AT
// were the document's alone: each delivery sent every list left open back to its top (read on dev, 2027-01-02).
//
// FOR THAT ONE RELOAD, never the device's memory: a filter found again the next day would hide a list from someone who
// typed nothing. Read once, by the boot that follows, and taken away.
import { NOW_SEARCH_KEY } from "../features/acquisition/now-filters";
import { TODO_SEARCH_KEY } from "../features/acquisition/todo-pills";
import { SETTINGS_STATE } from "../features/settings/state";
import { store } from "../lib/store-access";
import { places, type KeptPlaces } from "./kept-places";

const KEPT = "tm-kept-over-reload";

/** The search words of each list, « Suivis »' and « Découvrir »'s display, and the kind and the source « Ajouter » is set to. */
const KEYS: readonly string[] = ["q", "filter", NOW_SEARCH_KEY, TODO_SEARCH_KEY, "followMode", "sugMode", "addKind", "idProv"];

/** Keeps what is set on the page for the boot of the reload about to be made. */
export function keepOverReload(): void {
  try {
    const { state } = store.read();
    const set = Object.fromEntries(KEYS.filter((key) => typeof state[key] === "string").map((key) => [key, state[key]]));
    globalThis.sessionStorage.setItem(KEPT, JSON.stringify({ set, settings: SETTINGS_STATE.q, places: places.read?.() }));
  } catch {
    // Storage refused: the page comes back as it opens, and the update is made all the same.
  }
}

/**
 * Takes back what the reload just made kept, once.
 *
 * @returns The state to open on beside the opening one; empty when no update reloaded the page.
 */
export function takenOverReload(): Record<string, string> {
  try {
    const kept = JSON.parse(globalThis.sessionStorage.getItem(KEPT) ?? "null") as
      { set: Record<string, string>; settings: string; places?: KeptPlaces } | null;
    globalThis.sessionStorage.removeItem(KEPT);
    if (kept === null) return {};
    SETTINGS_STATE.q = kept.settings;
    if (kept.places) places.adopt?.(kept.places);
    return Object.fromEntries(Object.entries(kept.set).filter(([key]) => KEYS.includes(key)));
  } catch {
    return {};
  }
}
