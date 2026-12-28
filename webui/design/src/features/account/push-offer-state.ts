// WHO IS OFFERED NOTIFICATIONS AT THE APPLICATION'S OPENING, AND WHEN.
//
// The operator's ruling is both ways in: the line in Profil, and an offer at the opening of
// the INSTALLED application. The line is always there; the offer comes ONCE.
//
//   ONCE FOR AN ACCOUNT ON A DEVICE, marked as it is shown: « Non merci » is for good, and so
//   is an offer left on screen. Profil keeps the other way in. french-ok: the button's words
//
//   NEVER WHERE THERE IS NOTHING TO ASK: a browser tab, a permission already given or refused,
//   a server with no configuration, an account no type of notification is offered to.
//
//   CALMLY: some seconds after the opening, and only over a page at rest — no layer over it, no
//   screen, no field being typed in, no selection under way, the sign-in page gone.
import type { DeviceSupport } from "./push-device";

/** How long the application has been open before it asks anything. */
export const OFFER_AFTER_MILLISECONDS = 10_000;

/** How long it waits again when the page is not at rest. */
export const OFFER_RETRY_MILLISECONDS = 4_000;

const OFFERED_KEY = "tm-push-offered";

/** The accounts offered during this page's life — the memory of a mark the storage refused to keep. */
const offeredHere = new Set<string>();

/** The accounts this device's storage says were offered. */
function offeredAccounts(): string[] {
  try {
    const kept: unknown = JSON.parse(localStorage.getItem(OFFERED_KEY) ?? "[]");
    return Array.isArray(kept) ? kept.map(String) : [];
  } catch {
    return [];
  }
}

/**
 * Whether the account was offered notifications on this device before.
 *
 * @param account The signed-in account's id.
 * @returns True once it was.
 */
export function wasOfferedPush(account: string): boolean {
  return offeredHere.has(account) || offeredAccounts().includes(account);
}

/**
 * Marks the offer as made.
 *
 * @param account The signed-in account's id.
 */
export function markPushOffered(account: string): void {
  offeredHere.add(account);
  try {
    localStorage.setItem(OFFERED_KEY, JSON.stringify([...new Set([...offeredAccounts(), account])]));
  } catch {
    // Storage refused: the page remembers it for its own life.
  }
}

/**
 * Whether this device can be asked at all, before anything is read of the server.
 *
 * @param installed Whether the application runs installed.
 * @param device What the device can do.
 * @returns True in the installed application, on a permission never asked.
 */
export function canBeAsked(installed: boolean, device: DeviceSupport): boolean {
  return installed && device === "unasked";
}

/**
 * Whether the page is at rest: nothing over it, nothing being done.
 *
 * @param state The interface's state.
 * @param page The document.
 * @returns True when an offer interrupts nothing.
 */
export function atRest(state: Record<string, unknown>, page: Document = document): boolean {
  if (page.visibilityState !== "visible") return false;
  if (state.panelOpen || state.dialogOpen || state.drawerOpen || state.selMode) return false;
  const gate = page.getElementById("login");
  if (gate && !gate.hidden) return false;
  if (page.querySelector('[data-part="screen"][data-open]')) return false;
  return !page.activeElement?.matches("input:not([type=checkbox], [type=radio], [type=range]), textarea, select, [contenteditable]");
}
