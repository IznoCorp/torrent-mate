// THE FRAME'S OWN VERBS, declared to the tap registry.
//
// Six names the document's delegation answered until this phase: the page a
// control names, the two landings — `go` from a layer, `navgo` from the drawer
// — the drawer itself, a message, and the panel an element addresses. None of
// them belongs to a feature: each is the frame deciding what the shell does, so
// they live beside the page switch and the ladder rather than in anybody's
// feature directory.
//
// TWO NAMES COULD NOT COME, and neither is an oversight: `pipe` and `phase` are
// SERVER STATE by `check-state-ownership.py`'s own table, and that arm refuses a
// component — `app/` included, which it reads as one — writing such a key at a
// ceiling of zero. They stay on the engine's last delegation branch until their
// conversion (b·12 for the pipeline's endpoint), and the listener with them.
//
// THE DECLARATION RUNS AT MODULE EVALUATION, named once in
// `app/panel-contributions.ts`, like every other registration the boot names.
//
// THE PAGE IS REDRAWN THROUGH THE `redraw` DOOR (`app/redraw.ts`). It is not
// `store.touch()` here even though that is most of what it does: the redraw
// also settles a page id the navigation table does not carry, and a page write
// is the one place where that branch has a subject.
import { sharedQueryClient } from "../lib/query-client";
import { registerVerb } from "../lib/verbs";
import { store } from "../lib/store-access";
import {
  bridge,
  fillAddressedPanelDoor,
  fillFollowLinkDoor,
  resetLandingDial,
  panel,
  toast,
  redraw,
} from "../lib/shell-doors";
import { hideLayers, registeredLayers } from "./layers";
import { heldLeave } from "./leave-confirm";
import { rowFor } from "./navigation";
import { chooseRail, currentRail, isDesktop } from "./rail";
import { recordArrivalInPage, switchPage, switchPageFromLayer, type Landing } from "./page-switch";
import { holdLeavingOffset } from "./scroll-restoration";

/** The page showing right now — what a switch is told it is leaving. */
function currentPage(): string {
  return String(store.read().state.page);
}

/* A LANDING STARTS THE PAGE AT THE TOP, and the scrolling element is the
   frame's own port rather than the document: a page that kept the previous
   one's offset opened halfway down a list nobody had scrolled. The page LEFT
   keeps its offset for a Retour, taken here while it is still the page's. */
function scrollPortToTop(): void {
  holdLeavingOffset();
  const port = document.getElementById("port");
  if (port !== null) port.scrollTop = 0;
}

/**
 * Settles the history of a landing, from wherever it was asked.
 *
 * A landing asked from a LAYER settles the destination on the floor, so one
 * back from it reaches the page one entered from and not the layer one opened.
 * It is settled here rather than by letting the layer's close unwind and the
 * arrival push: a back is asynchronous, so its pop would land after the push
 * and overwrite it.
 *
 * @param fromLayer Whether the tap was made on a layer.
 * @param leaving The page being left.
 * @param name The verb's name, for the console when the write refuses.
 * @param landing How the tap lands (`landingOf`).
 */
function settleLanding(fromLayer: boolean, leaving: string, name: string, landing: Landing): void {
  try {
    if (fromLayer) switchPageFromLayer(leaving, landing);
    else switchPage(leaving, landing);
  } catch (error) {
    // ENGLISH, and not in `fr.json`: a console message is a tool message.
    console.error(`data-${name}: the navigation write refused`, error);
  }
}

/* WHAT CHOOSES A DESTINATION rather than follows a link: the bottom bar, and a
   menu's entry — the account menu's marks itself `data-destination`. */
const DESTINATION_MENU = '[data-part="shell/tab-bar"], [data-destination]';

/**
 * How a tap lands, read from WHERE it was made and WHAT it leads to (DESIGN § 3).
 *
 * The bar and the menus CHOOSE a destination: a bar page unwinds the trail
 * onto the floor (§ 16 rule 2, Q11), a menu page stacks on the page left (§ 16
 * as amended). A tap anywhere else — a page, a screen, a panel — is a LINK, and
 * a link stacks on what it was tapped on, the entry page included (Q12).
 *
 * @param page The destination.
 * @param chooser Whether the tap came from the bar or the menu.
 * @returns The landing.
 */
function landingOf(page: string, chooser: boolean): Landing {
  const barPage = rowFor(page)?.inBar === true;
  if (chooser) return barPage ? "unwind" : "stackOnPage";
  return "stack";
}

/* THE PAGE A CONTROL NAMES. Navigating CLOSES whatever is open above it:
   without that, one changed page while staying stuck on the media sheet. */
/* EACH OF THE THREE VERBS ASKS FIRST when the page it leaves holds edits that
   wait (C1, `app/leave-confirm.ts`): the confirmation runs the verb's own leave
   once the operator has chosen. What the leave reads of the tap is read BEFORE
   asking, while the tapped element is still where it was. */
registerVerb("page", (page, element) => {
  const menu = element.closest(DESTINATION_MENU) !== null;
  if (heldLeave(page, () => pageSwitch(page, menu), closeLeftLayer)) return;
  pageSwitch(page, menu);
});

/**
 * Closes the layer a leave was asked from — « Rester »'s second half.
 *
 * « Rester » gives the page back BARE: the menu or the account sheet the leave
 * was pressed in closes with the confirmation (the operator's « fermer, rester
 * sur réglages », C1's reader, 2026-09-30). Each close is guarded by its own
 * layer, so the one that is not open does nothing.
 */
function closeLeftLayer(): void {
  registeredLayers.close("drawer");
  registeredLayers.close("sheet");
}

/**
 * Puts a page chosen from another one back at its root, where its row says so.
 *
 * @param page The destination.
 * @param leaving The page left.
 */
function openAtRoot(page: string, leaving: string): void {
  if (page !== leaving && rowFor(page)?.opensAtRoot) resetLandingDial?.(page);
}

/**
 * Switches to the page a control names — the `page` verb's leave.
 *
 * @param page The destination.
 * @param chooser Whether the tap came from the bar or the menu.
 */
function pageSwitch(page: string, chooser: boolean): void {
  const leaving = currentPage();
  const landing = landingOf(page, chooser);
  hideLayers();
  store.write({ page });
  openAtRoot(page, leaving);
  scrollPortToTop();
  redraw();
  switchPage(leaving, landing);
}

/* A LANDING THAT CAN BE ASKED FROM A LAYER — the account menu's « Profil et
   préférences », and a panel's « Compléter » through the link door. Landing
   must LEAVE the layer: the menu's entry goes with it, a panel's is kept
   (D-L13-1) so Retour gives it back. */
/**
 * Lands on a page from a link, a layer included — the `go` verb, and the door a
 * feature's own verb follows a link through (« Compléter », `followLink`).
 *
 * @param page The destination.
 * @param dial The dial the link lands on, passed to the page unread.
 * @param chooser Whether the tap chose a destination (a menu's entry).
 * @param dials Every dial an address names, by its store field, for a link that is one (a notification's).
 */
function goTo(page: string, dial: string | undefined, chooser: boolean, dials?: Record<string, string>): void {
  const fromLayer = Boolean(history.state && history.state.layer);
  const leaving = currentPage();
  const landing = landingOf(page, chooser);
  registeredLayers.close("drawer", true);
  panel?.close(true);
  store.write({ page });
  /* AND THE PAGE PUTS ITS OWN DIAL BACK, through the door its feature fills:
     arriving at the acquisition page from elsewhere has always opened its first
     tab. The frame does not name that dial — it is the page's, and the write is
     made where it is understood. A control that names the dial it lands on
     (`data-dial`) has it passed along, unread. */
  resetLandingDial?.(page, dial);
  if (dials !== undefined) store.write({ ...dials, page });
  scrollPortToTop();
  redraw();
  // A LINK NAMING ANOTHER DIAL OF THE PAGE IT WAS TAPPED ON stacks over what it
  // was tapped on — the layer's or the screen's entry kept — so Retour gives it back.
  if (landing === "stack" && (dial !== undefined || dials !== undefined) && page === leaving) recordArrivalInPage();
  else settleLanding(fromLayer, leaving, "go", landing);
}

/**
 * Lands on the page an address names, as a link to it would; asking first is the caller's.
 *
 * @param page The destination.
 * @param dials The dials the address names, by their store field.
 */
export function landOnPage(page: string, dials: Record<string, string>): void {
  goTo(page, undefined, false, dials);
}

/**
 * Opens the screen an address names over what is drawn, as the screens' own openers do: a layer left for it keeps its
 * entry, and the router draws the screen from the address.
 *
 * @param address The screen's path and query.
 */
export function landOnScreen(address: string): void {
  registeredLayers.close("drawer", true);
  panel?.close(true);
  bridge.record({}, address);
}

/**
 * Lands on a page from a link, once a page with edits waiting has said so.
 *
 * @param page The destination.
 * @param dial The dial the link lands on.
 * @param chooser Whether the tap chose a destination.
 */
function goToOnceAsked(page: string, dial: string | undefined, chooser: boolean): void {
  if (heldLeave(page, () => goTo(page, dial, chooser), closeLeftLayer)) return;
  goTo(page, dial, chooser);
}

registerVerb("go", (page, element) => {
  goToOnceAsked(page, element.dataset.dial, element.closest(DESTINATION_MENU) !== null);
});

fillFollowLinkDoor((page, dial) => goToOnceAsked(page, dial, false));

/* A LANDING FROM THE DRAWER. The drawer is NOT a route, so its entry does not
   survive the destination. What the page left becomes depends on the
   destination (§ 16 as amended): a bar page unwinds the trail onto the floor, a
   menu page stacks on the page left, and the page one is on only closes the
   drawer. */
registerVerb("navgo", (page) => {
  if (heldLeave(page, () => menuLanding(page), closeLeftLayer)) return;
  menuLanding(page);
});

/**
 * Lands on the page a drawer entry names — the `navgo` verb's leave. Run after
 * a confirmation, it reads the drawer's entry again, which the confirmation's
 * own entry has given back by then.
 *
 * @param page The destination.
 */
function menuLanding(page: string): void {
  const fromDrawer = Boolean(history.state && history.state.layer === "drawer");
  const leaving = currentPage();
  const landing = landingOf(page, true);
  registeredLayers.close("drawer", true);
  store.write({ page });
  openAtRoot(page, leaving);
  scrollPortToTop();
  redraw();
  settleLanding(fromDrawer, leaving, "navgo", landing);
}

/**
 * Puts the account just signed in where it returns, or on its entry page
 * (round 10 Q7) — the gate's landing, kept with the three verbs because only
 * this file switches a page.
 * NO HISTORY ENTRY: signing in is not a step Retour walks back through.
 *
 * @param page The page to land on: the place the gate came up over, or the
 *     account's entry page.
 * @param dials The page's dial fields at that place, keyed by store field.
 */
export function landSignedIn(page: string, dials: Record<string, string> = {}): void {
  store.write({ ...dials, page });
}

/* THE DRAWER. Its entry is pushed so a back closes it, and a refusal of the
   history write leaves the drawer open rather than the interface stuck. */
function openDrawer(): void {
  // ON A DESKTOP THE MENU IS ALREADY THERE, pinned beside the content (DECIDED 2): asking for it
  // unfolds it when it is folded, and raises no layer — there is nothing to close.
  if (isDesktop()) {
    if (currentRail() === "collapsed") chooseRail("open");
    store.touch();
    return;
  }
  store.write({ drawerOpen: true });
  try {
    bridge?.pushLayer("drawer");
  } catch (error) {
    // ENGLISH, and not in `fr.json`: a console message is a tool message.
    console.error("data-drawer: the layer entry refused", error);
  }
}

registerVerb("drawer", () => {
  openDrawer();
});

/* « RÉESSAYER » ON A SURFACE THAT HOLDS NO READ OF ITS OWN: every active read is
   asked again, which is what the word promises. */
registerVerb("retry", () => {
  void sharedQueryClient?.refetchQueries({ type: "active" });
});

/* A MESSAGE A CONTROL CARRIES, said as it is written on the control. */
registerVerb("toast", (message) => {
  toast?.show({ message });
});

/* THE PANEL AN ELEMENT ADDRESSES. A card body opens its panel on a simple tap;
   a gallery reaches the same panel by a long press, timed where the press is.
   One entry point either way, so a surface states WHICH panel it wants and
   never how to build it. */
/* ONE PRODUCER PER KIND (served-state P2, DESIGN § 3.2): an address names its
   kind and the producer that answers it, and a kind this table does not carry
   opens nothing — it never falls to the follow panel with whatever follows the
   colon. The follow, card, folder and journey-sheet kinds are addressed by the
   id their card or follow serves; `media:` by a title from a card, by the medium's id from an address. */
const ADDRESSED_PRODUCERS: Readonly<Record<string, string | undefined>> = {
  sug: "suggestion",
  add: "add",
  torrent: "torrent",
  tracker: "tracker",
  reassign: "reassign",
  roster: "roster",
  role: "role",
  follow: "follow",
  journey: "journey",
  journeys: "journeys",
  acquisition: "acquisition",
  dossier: "dossier",
  ladder: "ladder",
  media: "media",
};

function openAddressedPanel(address: string): Promise<void> | undefined | void {
  const separator = address.indexOf(":");
  const kind = separator > 0 ? address.slice(0, separator) : "";
  const reference = address.slice(separator + 1);
  const producer = Object.hasOwn(ADDRESSED_PRODUCERS, kind) ? ADDRESSED_PRODUCERS[kind] : undefined;
  if (producer === undefined) {
    // ENGLISH, and not in `fr.json`: a console message is a tool message.
    console.warn("data-panel: no producer answers this kind, and nothing opens:", address);
    return;
  }
  return panel?.produce(producer, reference);
}

// A PANEL WHOSE READ IS OUT HOLDS WHAT WAS TAPPED until it opens.
registerVerb("panel", (address) => openAddressedPanel(address) ?? undefined);

/* THE PRESS READS THE SAME OPENER THROUGH A DOOR, because the gesture is still
   the engine's: it decides WHICH element a press addresses — the walk widens
   from a poster to the card that knows the panel — and opening is this
   module's. The door goes when the gesture does. */
fillAddressedPanelDoor((element) => {
  const address = (element as HTMLElement).dataset.panel;
  if (address !== undefined) void openAddressedPanel(address);
});
