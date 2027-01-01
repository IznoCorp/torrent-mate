// Système's doors onto its sections, each a page of its own under the index.
//
// A LINE OF THE INDEX (or a row of « À regarder ») enters its section, which PUSHES an entry: Retour gives the index
// back where it was read, the scroll following the entry. A BLOCK'S DOOR elsewhere (« Voir les disques »,
// `data-dial="disks"`) lands on the section through the page switch, and Retour returns where it was tapped.
import { addressSeam, SYSTEM_SECTIONS } from "../../lib/addresses";
import { isBeside, readFromTop, showBeside } from "../../lib/beside";
import { navigationState } from "../../lib/navigation-entry";
import { bridge, fillLandingDoor, redraw, replaceAddress } from "../../lib/shell-doors";
import { store } from "../../lib/store-access";
import { registerVerb } from "../../lib/verbs";

// The page this door answers for.
const SYSTEM_PAGE = "sys";

/** What a section's entry carries when the index pushed it: the way back to the index is one step back. */
const FROM_INDEX = "sysFromIndex";

/** The section a desktop shows beside the index when the address names none: the first of the index. */
export const DEFAULT_SECTION = SYSTEM_SECTIONS[0];

/**
 * Shows one section beside the index.
 *
 * @param section The section's id.
 */
export function showSection(section: string): void {
  store.write({ sysSection: section });
  showBeside();
}

/**
 * Enters one section from the index.
 *
 * THE ENTRY IS WRITTEN BEFORE THE DRAWING: the scroll of the index is read as the entry is left.
 *
 * @param section The section's id.
 */
function openSection(section: string): void {
  if (!section) return;
  // BESIDE THE INDEX there is nothing to enter: the address is replaced, and the key stays on the row tapped.
  if (isBeside()) return showSection(section);
  (document.activeElement as HTMLElement | null)?.blur();
  store.write({ sysSection: section });
  bridge.record({ ...navigationState(), [FROM_INDEX]: true }, addressSeam.compose(store.read().state));
  redraw();
  readFromTop();
}

/**
 * Goes back to the index: one step back where the index pushed the section, else — a typed address, a door from
 * another page — the index takes the entry's place.
 */
function openIndex(): void {
  if ((history.state as Record<string, unknown> | null)?.[FROM_INDEX] === true) {
    bridge.back();
    return;
  }
  store.write({ sysSection: "" });
  replaceAddress?.();
  redraw();
  readFromTop();
}

registerVerb("system-section", openSection);
registerVerb("system-index", openIndex);

fillLandingDoor((page, dial) => {
  if (page === SYSTEM_PAGE) store.write({ sysSection: dial ?? "" });
});
