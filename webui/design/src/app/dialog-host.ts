// THE CONFIRMATION'S VERBS, and the seam the dying engine says them through.
//
// `app/panel-host.ts` is the precedent, term for term: a DESCRIPTOR of facts
// crosses and the markup is the component's. What crossed before was an HTML
// STRING — several hundred characters of template with the escaping done by
// hand at every interpolation, and the heading read back out of it afterwards
// so the layer could name itself.
//
// THE WRITE IS FLUSHED SYNCHRONOUSLY, and it is the same subtlety the panel
// host records. A producer closes the sheet and opens a dialog on its NEXT
// line, and both raise the same shared scrim: a commit landing a frame later
// would clear the scrim out from under the dialog. Flushing keeps the ordering
// every caller already relies on.
import i18next from "i18next";
import { flushSync } from "react-dom";

import { registerLayer, unwindLayer } from "./layers";
import type { DialogDescriptor } from "../ui/dialog/contract";
import { store } from "../lib/store-access";
import { bridge, fillDialogDoor, toast } from "../lib/shell-doors";
import { accountQuery, heldRights } from "../lib/account";
import { sharedQueryClient } from "../lib/query-client";
import { RIGHTS, type Right } from "../lib/rights";

declare global {
  interface Window {
    /** The confirmation's verbs, as the engine's producers say them. */
    __dialog?: {
      open: (descriptor: DialogDescriptor) => void;
      /** Puts `next` where `previous` stands; false once `previous` is no longer open. */
      replace: (previous: DialogDescriptor, next: DialogDescriptor) => boolean;
      close: (pop?: boolean) => void;
      isOpen: () => boolean;
      /** Closes it, and says why, once a right the account held as it opened is gone. */
      standAgain?: () => void;
    };
  }
}

/** The confirmation's verbs, filled at install. */
export let dialog: Window["__dialog"];

function isOpen(): boolean {
  return store.read().state.dialogOpen === true;
}

/** What the account held as the confirmation on screen opened. */
let heldAtOpening: readonly Right[] = [];

/** The rights the account holds now. */
const rightsNow = (): readonly Right[] => RIGHTS.filter(heldRights().holds);

/**
 * Reads the account again, one of its rights having moved, and closes the confirmation where one is gone.
 *
 * WHICH RIGHT A CONFIRMATION ASKS is the act's own matter, and it says none here: one lost closes it, rather than leave
 * a button that can only be refused. A right gained changes nothing of it.
 */
async function standAgain(): Promise<void> {
  if (!isOpen() || sharedQueryClient === undefined) return;
  try {
    await sharedQueryClient.fetchQuery({ ...accountQuery, staleTime: 0 });
  } catch {
    // NO ANSWER PROVES NOTHING: the confirmation stays, and the server judges its act.
    return;
  }
  if (!isOpen() || heldAtOpening.every(heldRights().holds)) return;
  closeDialog();
  toast?.show({ message: i18next.t("navigation.dialogWithdrawn") });
}

function openDialog(descriptor: DialogDescriptor): void {
  heldAtOpening = rightsNow();
  // The layer first, the history entry second — `openPanel`'s own order.
  flushSync(() =>
    store.write({ dialogDescriptor: descriptor, dialogOpen: true }),
  );
  try {
    // B-229. D1's third tier reads « Transient: no URL, but Back still closes
    // it », and names a confirmation as its example. This entry is what makes
    // that true: without it a hardware Back popped the entry UNDER the dialog —
    // a page, or the exit guard — with the dialog still up.
    bridge.pushLayer("dialog");
  } catch (error) {
    // Silence would leave the interface showing a dialog with no history entry
    // recording it, which is the disagreement DOIT-10 forbids and which Back
    // would then resolve by leaving the page.
    // ENGLISH, and not in `fr.json`: a console message is a tool message.
    console.error("openDialog: navigation write failed", error);
  }
}

/**
 * Draws another confirmation in the place of the one on screen, its history entry kept: one that waited on a read now
 * says what it learnt.
 *
 * @param previous The confirmation that stands.
 * @param next What takes its place.
 * @returns False where `previous` is no longer the one open: it was closed, or another was opened.
 */
function replaceDialog(previous: DialogDescriptor, next: DialogDescriptor): boolean {
  if (!isOpen() || store.read().state.dialogDescriptor !== previous) return false;
  store.write({ dialogDescriptor: next });
  return true;
}

function closeDialog(pop?: boolean): void {
  if (!isOpen()) return;
  flushSync(() => store.write({ dialogOpen: false }));
  // `pop` means the entry is already being popped by the gesture that got us
  // here; otherwise the layer unwinds its own, through the ladder's latch.
  if (!pop) unwindLayer("dialog");
}

export function installDialogHost(): void {
  dialog = { open: openDialog, replace: replaceDialog, close: closeDialog, isOpen, standAgain: () => void standAgain() };
  fillDialogDoor(dialog);
  // ON THE LADDER, as a registration. What Back does with that rung is B-229
  // and lands in its own commit; being ASKABLE is this one's.
  registerLayer("dialog", { isOpen, close: (pop) => closeDialog(pop) });
}
