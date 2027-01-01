// A NOTIFICATION TAPPED WHILE THE APPLICATION IS OPEN lands by the interface's own router.
//
// The worker (`sw.js`, `notificationclick`) used to load the open window again at the notification's address: a weight
// typed in « Classement des releases » and not saved was lost without a word, since only the moves made inside the
// application ask (`leave-confirm.ts`). It now hands the address over, and the page goes there as a link would.
//
// THE PAGE ANSWERS THAT IT TAKES THE TAP, or does not: a window that says nothing in time (one of an older version, one
// a phone froze) or that says no (the sign-in screen) is loaded at the address by the worker, as before. A tap read
// after that time is the worker's already, and is left to it.
import { addressSeam, NOT_FOUND_PAGE } from "../lib/addresses";
import { sharedQueryClient } from "../lib/query-client";
import { bridge, panel } from "../lib/shell-doors";
import { needsFor } from "../ui/panel/contract";
import { reopenPanelWhenReady } from "./arrival";
import { landOnPage, landOnScreen } from "./frame-verbs";
import { registeredLayers } from "./layers";
import { heldLeave } from "./leave-confirm";
import { heldRights } from "../lib/account";
import { mayRead } from "../lib/rights";
import { walk } from "./page-switch";
import { askPanel, stillAsked } from "./panel-moves";

/** What the worker says of a tap; `sw.js` writes the same names. */
type Tap = {
  type: "notification-tap";
  /** The tap itself, the same when it is said twice. */
  id: string;
  /** The address of the application the notification leads to. */
  link: string;
  /** Until when the worker waits for an answer, in epoch milliseconds. */
  until: number;
};

/** The worker's own script: a message from anything else is not one of its taps. */
const WORKER_PATH = "/sw.js";

/** The taps already taken, the last ones only. */
const taken: string[] = [];
const TAKEN_KEPT = 20;

/**
 * Whether a message is a tap our own worker says.
 *
 * @param event What the page received from a worker.
 * @returns True for one of its taps.
 */
function isTap(event: MessageEvent): event is MessageEvent<Tap> {
  const script = (event.source as { scriptURL?: unknown } | null)?.scriptURL;
  if (typeof script !== "string") return false;
  const from = new URL(script, location.origin);
  const said = event.data as Partial<Tap> | null;
  return from.origin === location.origin && from.pathname === WORKER_PATH
    && said?.type === "notification-tap" && typeof said.id === "string" && typeof said.link === "string"
    && typeof said.until === "number";
}

/**
 * Reads an address of this application.
 *
 * @param link What was asked.
 * @returns It, or null for any other origin and for what is no address.
 */
function ownAddress(link: string): URL | null {
  try {
    const address = new URL(link, location.origin);
    return address.origin === location.origin ? address : null;
  } catch {
    return null;
  }
}

/**
 * Goes to an address, once what would be lost has been asked about.
 *
 * @param address It.
 */
function goThere(address: URL): void {
  const { pathname, search, hash } = address;
  if (pathname + search === location.pathname + location.search) return;
  const arrival = addressSeam.parse(pathname, search);
  if (arrival.notFound !== undefined || arrival.signIn) {
    // AN ADDRESS THIS VERSION DOES NOT SERVE, a newer one's: the document is loaded there, asked about first.
    const load = () => location.assign(pathname + search + hash);
    if (!heldLeave(NOT_FOUND_PAGE, load)) load();
    return;
  }
  const panelToo = () => {
    const named = arrival.panel;
    if (named !== undefined) onceSettled(() => void openNamedPanel(named, search));
  };
  if (arrival.screen) {
    // A SCREEN STACKS over what is drawn, whose draft waits under it for the Retour: nothing is lost, nothing asked.
    landOnScreen(pathname + addressSeam.withoutPanel(search));
    panelToo();
    return;
  }
  const land = () => {
    landOnPage(arrival.page, arrival.dials);
    panelToo();
  };
  if (!heldLeave(arrival.page, land)) land();
}

/**
 * Opens the panel an address names over the page landed on.
 *
 * WHAT A NOTIFICATION ANNOUNCES IS OFTEN NEWER THAN WHAT THE OPEN PAGE HAS READ, where a document loaded read it all
 * again: a subject the reads in hand do not carry is looked for in fresh ones, before it is said to be missing.
 *
 * @param named The panel, `<kind>:<subject>`.
 * @param search The address's query.
 */
async function openNamedPanel(named: string, search: string): Promise<void> {
  const [kind] = named.split(":", 1);
  const subject = named.slice(kind.length + 1);
  if (!panel.holds(kind, subject)) {
    const asked = askPanel();
    // `prefetchQuery` never refuses: a read that failed is said by the reopening, which finds the subject missing.
    await Promise.all(needsFor(kind, subject).filter((required) => mayRead(required, heldRights))
      .map((required) => sharedQueryClient?.prefetchQuery({ ...required, staleTime: 0 })));
    if (!stillAsked(asked)) return;
  }
  reopenPanelWhenReady(search, false);
}

/**
 * Does something once the history's writes under way have landed: a panel's entry goes on top of its page's.
 *
 * @param act What to do.
 */
function onceSettled(act: () => void): void {
  if (walk.afterUnwind === null) act();
  else setTimeout(() => onceSettled(act), 16);
}

/**
 * Follows a tap, a confirmation still open closed first: its entry is popped before anything is written over it.
 *
 * @param address Where the tap leads.
 */
function follow(address: URL): void {
  if (!registeredLayers.isOpen("dialog")) {
    goThere(address);
    return;
  }
  const entryLaid = (history.state as { layer?: string } | null)?.layer === "dialog";
  registeredLayers.close("dialog");
  if (!entryLaid) {
    goThere(address);
    return;
  }
  walk.afterUnwind = () => {
    goThere(address);
    return true;
  };
}

/**
 * Takes a tap, or leaves it to the worker.
 *
 * @param event What the worker said.
 */
function onMessage(event: MessageEvent): void {
  if (!isTap(event) || Date.now() > event.data.until) return;
  const address = ownAddress(event.data.link);
  const atTheGate = document.getElementById("login")?.hidden === false;
  if (address === null || atTheGate || bridge === undefined) {
    event.ports[0]?.postMessage(false);
    return;
  }
  event.ports[0]?.postMessage(true);
  if (taken.includes(event.data.id)) return;
  taken.push(event.data.id);
  if (taken.length > TAKEN_KEPT) taken.shift();
  follow(address);
}

/** Listens to the worker's taps, for the document's lifetime. */
export function installNotificationTap(): void {
  globalThis.navigator?.serviceWorker?.addEventListener("message", onMessage);
}
