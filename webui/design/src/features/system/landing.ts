// Système's doors onto its sections, each a page of its own under the index.
//
// A LINE OF THE INDEX (or a row of « À regarder ») enters its section, which PUSHES an entry: Retour gives the index
// back where it was read, the scroll following the entry. A BLOCK'S DOOR elsewhere (« Voir les disques »,
// `data-dial="disks"`) lands on the section through the page switch, and Retour returns where it was tapped.
import { addressSeam } from "../../lib/addresses";
import { navigationState } from "../../lib/navigation-entry";
import { bridge, fillLandingDoor, redraw, replaceAddress } from "../../lib/shell-doors";
import { store } from "../../lib/store-access";
import { registerVerb } from "../../lib/verbs";

// The page this door answers for.
const SYSTEM_PAGE = "sys";

/** What a section's entry carries when the index pushed it: the way back to the index is one step back. */
const FROM_INDEX = "sysFromIndex";

/**
 * Puts the port at its top: a section and the index are read from their start.
 */
function toTop(): void {
  const port = document.getElementById("port");
  if (port !== null) port.scrollTop = 0;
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
  (document.activeElement as HTMLElement | null)?.blur();
  store.write({ sysSection: section });
  bridge.record({ ...navigationState(), [FROM_INDEX]: true }, addressSeam.compose(store.read().state));
  redraw();
  toTop();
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
  toTop();
}

registerVerb("system-section", openSection);
registerVerb("system-index", openIndex);

fillLandingDoor((page, dial) => {
  if (page === SYSTEM_PAGE) store.write({ sysSection: dial ?? "" });
});
