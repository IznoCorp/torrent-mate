// THE LADDER — the layers as registrations, and what Back does with them.
//
// A layer registers itself — a name, an `isOpen`, a `close(pop)` — and the
// ladder walks the registrations in RANK, never in the order they happened to
// register: the dialog, then the drawer, then the sheet. The walker never knows
// a layer's markup.
//
// THE STATE IS THE REGISTRATION'S, NEVER THE DOM'S. A caller asks in the middle
// of its own task (« is a layer up before I open a screen? ») and the answer
// must be right at that instant, whatever React has painted — the same reason
// `panel.isOpen()` reads the store.
import i18next from "../i18n";
import { addressSeam, pageDialsAt } from "../lib/addresses";
import {
  entryIndex,
  entryPatch,
  layerRecordOf,
  TRAIL_KEY,
  type LayerRecord,
  type TrailStop,
} from "../lib/navigation-entry";
import { bridge, panel, redraw, toast } from "../lib/shell-doors";
import { store } from "../lib/store-access";
import { reopenAddressedPanel } from "./addressed-panels";
import { heldBack, heldScreen } from "./leave-confirm";
import { BACK_WINDOW, recordPath, walk } from "./page-switch";

export type LayerRegistration = {
  /** Whether it is up right now. */
  isOpen: () => boolean;
  /**
   * Closes it.
   *
   * Args:
   *     pop: True when the entry is already being popped by the gesture that
   *         got here, so the layer must not unwind one of its own.
   */
  close: (pop?: boolean) => void;
};

const layers = new Map<string, LayerRegistration>();

/* THE RANK. Back closes the first of these that is open, and nothing else. */
const RANK = ["dialog", "drawer", "sheet"] as const;

/**
 * Registers a layer under a name the ladder walks.
 *
 * Args:
 *     name: The rung's name — `"drawer"`, `"dialog"`, `"sheet"`.
 *     registration: What the walker may ask and say.
 *
 * Returns:
 *     The way to take it off the ladder again.
 */
export function registerLayer(
  name: string,
  registration: LayerRegistration,
): () => void {
  layers.set(name, registration);
  return () => {
    if (layers.get(name) === registration) layers.delete(name);
  };
}

/** The registrations, as the ladder walks them. */
export const registeredLayers = {
  isOpen: (name: string) => layers.get(name)?.isOpen() === true,
  close: (name: string, pop?: boolean) => layers.get(name)?.close(pop),
  // Published so a rule can ask what is ON the ladder rather than assume it: a
  // rung that stopped registering is invisible to every hold shaped like « Back
  // closed the thing that was open ».
  names: () => [...layers.keys()],
};

/**
 * Restores the page an entry names, without touching history.
 *
 * The layers are hidden, the store written with the entry's page and dials, the
 * port put back at the top when the entry names a new place, and the page drawn.
 * THE KEYS ARE WRITTEN OUT, one by one: the ownership guard refuses a store write
 * whose argument it cannot read, and a patch forwarded whole is exactly that.
 *
 * Args:
 *     patch: The page and the dials the entry carries.
 */
function restorePage(patch: Record<string, unknown>): void {
  hideLayers();
  store.write({
    page: patch.page,
    acqTab: patch.acqTab,
    libLens: patch.libLens,
    libMode: patch.libMode,
    libCat: patch.libCat,
    sortKey: patch.sortKey,
    sortReversed: patch.sortReversed,
    maintTopic: patch.maintTopic,
    sysSection: patch.sysSection,
    cfgTopic: patch.cfgTopic,
    trackersTab: patch.trackersTab,
    trackersFilter: patch.trackersFilter,
    trackersObligation: patch.trackersObligation,
    playTab: patch.playTab,
    playPerson: patch.playPerson,
    playPeriod: patch.playPeriod,
    playKind: patch.playKind,
    playDevice: patch.playDevice,
  } as Parameters<typeof store.write>[0]);
  if (patch.page || patch.libLens) {
    const port = document.querySelector("#port");
    if (port) port.scrollTop = 0;
  }
  redraw();
}

/**
 * Puts a page's dials back as an entry holds them, drawing only when one moved.
 *
 * Args:
 *     dials: The dial fields and the values the entry holds.
 */
function restoreDials(dials: Record<string, string>): void {
  const state = store.read().state as Record<string, unknown>;
  if (Object.entries(dials).every(([field, value]) => String(state[field] ?? "") === value)) return;
  store.write(dials as Parameters<typeof store.write>[0]);
  redraw();
}

/* Closing WITHOUT touching history. Chaining the « normal » close functions made
   `history.back()` pop past our own entries and leave the page entirely. */
export function hideLayers(): void {
  registeredLayers.close("drawer", true);
  registeredLayers.close("sheet", true);
  // The scrim is DERIVED, not written: `ui/sheet.tsx` raises it while any
  // scrim-backed layer is open, so clearing the layers clears it.
  registeredLayers.close("dialog", true);
}

/* The scrim covers three layers at once and a tap on it closes whichever is up;
   the drawer's swipe and Escape close through the same verb, so one gesture
   never has two answers. */
export function closeLayers(): void {
  registeredLayers.close("dialog");
  registeredLayers.close("sheet");
  registeredLayers.close("drawer");
}

/* A layer that closes itself pops the entry it pushed — and that pop must not be
   read as a navigation. The entry underneath describes where one ALREADY is, so
   applying it undoes whatever the close was accompanied by: tapping a drawer
   entry changed the page, then the drawer's own pop put the previous page back,
   and every entry in the drawer led nowhere.

   So an unwind announces itself, and the back handler consumes the announcement
   instead of interpreting the event. Two guards matter:

   · The name is checked against the entry actually on top, because only the
     layer that pushed it may pop it. Three close functions run in a row on the
     scrim, and without the name the second would pop an entry belonging to the
     page underneath.
   · One unwind is in flight at a time. A back is asynchronous, so
     `history.state` still reads the entry we just asked to pop, and a second
     call within the same task would ask for one entry too many. */
let unwindInProgress = 0;
/* WHICH LAYER'S OWN UNWIND IS IN FLIGHT, null for a settlement of several entries. */
let unwinding: string | null = null;

/**
 * Pops the entry a layer pushed, announced so the handler does not read it.
 *
 * Args:
 *     name: The layer closing itself.
 */
export function unwindLayer(name: string): void {
  if (unwindInProgress) return;
  if (!history.state || history.state.layer !== name) return;
  unwindInProgress += 1;
  unwinding = name;
  try {
    bridge.back();
  } catch {
    unwindInProgress -= 1;
    unwinding = null;
  }
}

/**
 * Whether an entry is being taken back: what is written now would be overtaken by the move.
 *
 * @returns True until it lands.
 */
export function entryUnwinding(): boolean {
  return unwindInProgress > 0;
}

/* A settlement of SEVERAL entries at once (the bridge's `rewind`) announces
   itself through the same latch — and raises it by ONE, never by the number of
   entries: the browser coalesces a multi-entry traversal into a SINGLE popstate,
   fired at the destination. Measured: `history.go(-2)` reports one pop, where
   two `history.back()` calls issued in the same task report two. Raising the
   latch by n would leave the surplus standing and swallow the operator's next
   real back.

   No named-entry check here, unlike `unwindLayer`: what is being settled is a
   WALK of several entries whose top one is not necessarily a layer. The caller
   counts what it stacked and is the only one that can. */
export function announceEntries(entryCount: number): void {
  if (entryCount > 0) unwindInProgress += 1;
}

/**
 * Puts back the panel an entry records, on that entry.
 *
 * Args:
 *     record: The kind and subject the entry was written for.
 *     drawn: True when nothing is open and the panel RETURNS — a Back from
 *         the screen it was left for. The reopening then runs inside a view
 *         transition, so the open panel is captured NEW under its
 *         `leaving-panel` name and the stylesheet draws its return as the
 *         departure read backwards. Motion is not decided here: under reduced
 *         motion the panel carries no name and nothing moves.
 */
function reopenPanelOfRecord(record: LayerRecord, drawn = false): void {
  const reopen = () =>
    panel.openOnCurrentEntry(() => panel.produce(record.kind, record.subject));
  if (drawn && document.startViewTransition) document.startViewTransition(reopen);
  else reopen();
}

type NavigationEntry = {
  tm?: string;
  layer?: string;
  page?: string;
  [dial: string]: unknown;
};

/**
 * What a Back, a Forward or a jump does — the ladder's handler.
 *
 * The bridge hands over the state of the entry now CURRENT, which is the entry
 * the gesture landed on, and the DIRECTION: one entry shape means opposite
 * things stepped onto forwards and stepped back onto.
 *
 * Args:
 *     current: The state of the entry the gesture landed on.
 *     direction: `BACK`, `FORWARD` or `GO`.
 *     left: The path the gesture left, as the address bar held it.
 */
export function onEngineBack(
  current: unknown,
  direction: "BACK" | "FORWARD" | "GO",
  left: string,
): void {
  // Our own unwind, announced by the caller that issued it. It is not a back
  // gesture, so it is never INTERPRETED — but consuming it is not the whole
  // handling: a caller that rewound in order to write on the entry it lands on
  // leaves that write here, and this is the moment it becomes safe to make.
  // Read before the layer guards, because the layer is already gone by the
  // time its pop lands.
  if (unwindInProgress) {
    unwindInProgress -= 1;
    const settle = walk.afterUnwind;
    walk.afterUnwind = null;
    if (settle) settle();
    const unwound = unwinding;
    unwinding = null;
    /* A PANEL CLOSED OVER ANOTHER LEAVES NO ENTRY OF EITHER. The page is what is on screen, and the entry landed on
       is the first panel's: the address named a panel nobody saw, one Back did nothing and a reload opened it
       (a tracker's panel after « Valider » in its threshold's, dev, 2026-12-27). A Back still gives the first one
       back: that is the branch below, and no close announces it. */
    if (unwound === "sheet" && !registeredLayers.isOpen("sheet")) unwindLayer("sheet");
    return;
  }

  /* A RETOUR THAT STEPPED OFF A SCREEN with changes unsaved is held, and asks — whatever it landed on. A layer over
     that screen is not this case: its entry carries the screen's own address. */
  if (direction === "BACK" && heldScreen(left)) return;

  /* A layer first: it is what sits on top, and it is what a back closes. THE
     DIALOG IS THE TOP RUNG (B-229): D1's third tier reads « Transient: no URL,
     but Back still closes it » and names a confirmation as its example. */
  for (const name of RANK) {
    if (registeredLayers.isOpen(name)) {
      registeredLayers.close(name, true);
      /* A PANEL LEFT FOR ANOTHER PANEL keeps its entry too: the one closed
         here was opened over it, and the entry landed on records the panel
         underneath, so it is put back — the same reopening a Back from a
         screen gets, one rung higher. */
      const under = name === "sheet" ? layerRecordOf(current, "sheet") : undefined;
      if (under) reopenPanelOfRecord(under);
      return;
    }
  }

  const state = current as NavigationEntry | null;
  /* A layer entry stood on with nothing open — and ONE SHAPE decides it: a
     layer left for an arrival keeps its entry, and the entry records what
     reopens it (its kind, its subject and the page it was opened on).

     So the entry is REOPENED when the interface is still on the page it was
     opened on: a Back from the screen an action opened, or a Forward back onto
     the panel. Nothing is pushed, because this entry IS the panel's.

     And when the page has changed under it — a link of the panel led
     elsewhere and stacked there — a Back gives back the page the panel was
     opened on, then the panel.

     An entry that records nothing — a panel no kind produces — keeps the
     direction's old reading: a Forward asks for its address again, a Back
     steps over it, and that second pop is READ, through the `tm: "nav"`
     branch below, exactly as the operator's own second back. */
  if (state && state.layer === "sheet" && !registeredLayers.isOpen("sheet")) {
    const record = layerRecordOf(state, "sheet");
    const samePage = record?.openedOn === String(store.read().state.page ?? "");
    if (record && (direction === "FORWARD" || samePage)) {
      /* THE PAGE AS THE ENTRY LEFT IT: an arrival inside the same page (« Voir
         les torrents » lands on another tab of « Trackers ») moved its dials,
         and Retour gives them back with the panel. */
      if (samePage && addressSeam.parse(location.pathname, location.search).page === record.openedOn)
        restoreDials(pageDialsAt(location.pathname, location.search));
      reopenPanelOfRecord(record, true);
      return;
    }
    /* A PANEL LEFT FOR ANOTHER PAGE by one of its links (§ 16, Q12: a link
       stacks, the layer's entry kept): Retour gives back the page it was
       opened on, then the panel. The page switches of the bar and the menus
       unwind the trail, so no switch buries a panel's entry any longer. */
    if (record && record.openedOn && direction === "BACK") {
      if (heldBack(record.openedOn)) return;
      restorePage({ ...entryPatch(store.read().state), page: record.openedOn });
      reopenPanelOfRecord(record, true);
      return;
    }
    if (direction === "FORWARD") {
      reopenAddressedPanel(location.search, true);
      return;
    }
    bridge.back();
    return;
  }

  if (state && state.tm === "nav") {
    /* A RETOUR THAT WOULD LEAVE A PAGE WITH EDITS WAITING is held, and asks
       (C1) — before anything of the landing is read or written. */
    if (direction === "BACK" && heldBack(String(state.page ?? ""))) return;
    walk.armedExit = 0;
    /* BACK UNDER THE FLOOR, and it is a BACK that lowers the flag — never a
       FORWARD — and only in a session that arrived without one. There the floor
       was laid by a switch rather than by the boot, so a Back can land beneath
       it, and left raised the way out steps back onto the exit guard. A FORWARD
       RETRACES, IT DOES NOT DESCEND: lowering the flag on it made a cold
       not-found arrival grow its stack by two entries per Back+Forward cycle. A
       GO is left alone: its delta is not reported, and the flag is better left
       raised than lowered on a guess. */
    if (
      walk.arrivalWithoutFloor &&
      direction === "BACK" &&
      state.page !== addressSeam.homePage
    )
      walk.homeFloorExists = false;
    walk.driven = true;
    restorePage(entryPatch(state));
    walk.driven = false;
    return;
  }

  /* A SCREEN'S ENTRY stepped back onto from the page one of its links led to
     (§ 16, Q12: a link stacks): the router draws the screen by its address,
     and the page under it is the top of the trail the entry carries — put back
     when the interface is on another. */
  const trail = state && state.tm === undefined && state.layer === undefined
    ? state[TRAIL_KEY] : undefined;
  if (Array.isArray(trail) && trail.length > 0) {
    const top = trail[trail.length - 1] as TrailStop;
    const under = String(top.page);
    /* ABOVE its page's own entry, or it is the page's entry itself — which a
       driven state leaves naming another page than the one drawn. */
    if (top.at < entryIndex(state) && under !== String(store.read().state.page ?? "")) {
      if (direction === "BACK" && heldBack(under)) return;
      restorePage({ ...entryPatch(store.read().state), page: under });
      return;
    }
  }

  // Ownership, once more, decided by the entry's own SHAPE: only an entry that
  // carries the guard's own marker (written once, at boot) is the guard. An
  // entry the ROUTER wrote for a screen carries neither `layer` nor `tm`, and
  // the router has already re-rendered by the new URL, so a true no-op is the
  // correct handling — reading it as the guard armed the exit warning and
  // rewrote the address over the router's search params.
  if (!(state && state.tm === "garde")) return; // french-ok: the exit guard's entry marker, written by the boot

  // The guard was popped: there is nowhere left to go back to.
  const now = Date.now();
  if (walk.armedExit && now - walk.armedExit < BACK_WINDOW) {
    walk.armedExit = 0;
    // Nothing is put back: from the guard, one more back leaves the document —
    // which is what closes an installed app on Android.
    bridge.back();
    return;
  }
  walk.armedExit = now;
  // Where one IS is pushed back on, so the route does not change and the next
  // back lands on the guard again.
  recordPath();
  toast?.show({ message: i18next.t("message.oneMoreBack") });
}
