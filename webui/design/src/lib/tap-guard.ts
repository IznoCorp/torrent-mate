// A TAP ACTS ON WHAT THE FINGER AIMED AT, never on what has just arrived under it.
//
// THE DEFECT, played on dev with real taps (2026-12-26). A panel's act closes the panel at the tap: the second tap
// of a double tap fell through the closing panel onto the card beneath and opened another medium; three quick taps
// on « Ajouter » asked to follow two films, one of them never chosen; a card marked as seen left the list and
// handed its successor the second tap, which marked a second medium; the confirmation of a cut access opened a role
// under the closing dialog. Each is one gesture answered twice, the second time by something nobody looked at.
//
// TWO FACTS DECIDE, and neither names a surface, so every panel, dialog, list and message is held without its
// caller doing anything:
//
//   A LAYER ARRIVES. From the moment a panel, a dialog or the drawer opens or gives its place to another and for as
//   long as its own slide lasts, no tap is taken anywhere: what is seen is not yet what is there.
//
//   A LAYER LEAVES. The page under it is there and still: a tap on it is meant, and is taken at once. Two are not: one
//   that lands on the layer itself, still on its way out, and one that lands where the last did — the second of a double
//   tap, falling through. Every tap was refused for the whole slide, without a word (dev, 2026-12-29).
//
//   THE CONTROL UNDER THE LAST TAP HAS JUST CHANGED. The place of a tap is looked at again after it; a tap at that
//   same place is taken only once the control now there has been there `SETTLE_MILLISECONDS`. The SAME control may
//   be tapped again at once: a stepper, a switch — an act that must not run twice holds itself.
//   NOR IS IT A NEWCOMER WHEN IT COMES BACK to a place that stayed empty: « Relancer » left with its card, came back with
//   it and dropped every tap for a second (dev, 2026-12-30). Nothing else was there to aim at. Where another control had
//   taken the place, a tap that lands with its return was meant for that one: it is refused, and starts no new wait.
//
// WHY 450 ms. It is `--duration-4`, the panel's own slide and the longest movement of the interface: a person cannot
// have read a control and decided to press it sooner than it has arrived. A refused tap counts as another change
// of the place, so a burst — five taps, 180 ms or 400 ms apart — is one gesture to its end. A tap ANYWHERE ELSE
// waits for a layer that arrives only (300 ms for a dialog or the drawer, 450 ms for a panel). What a layer's own slide brings under the finger counts from the slide's start: a panel's button is
// taken once the panel is still, and what a dialog uncovered 450 ms after it closed, not at its 300 ms.
//
// A THIRD FACT, FOR THE BURST SLOWER THAN A SLIDE. Taps 500 ms to a second apart each wait long enough for what the
// last one uncovered: « Ajouter » closed its panel, the next tap opened the next film's, and the one after asked for
// that film (2026-12-26). So while taps keep coming at ONE PLACE, less than `CHAIN_MILLISECONDS` apart, and once one
// of them has ACTED (what was under it left, and nothing opened in its stead), a tap may still open what lies there,
// never act in what was opened that way. A person who opens a card and acts in it is not held: nothing had acted
// before. Nor is one who goes on elsewhere, or at the same place after a pause.
//
// NOR DOES IT ACT ON WHAT TOOK THE PLACE OF WHAT IT ACTED ON, with nothing opened in between: « Marquer comme vu »
// tapped twice 500 ms apart marked two cards, the second one risen where the first had been; « Pas intéressé » tapped
// three times undid itself, the toast's « Annuler » risen where the button had been (2026-12-26). The same control is
// tapped as often as wanted, and what only shows something (a card, a tab, the way back) is no act.
//
// AN ACT THAT CLOSED ITS LAYER UNCOVERS WHAT NOBODY AIMED AT, act or not: « Retirer le suivi » tapped again 800 ms
// later opened the Médiathèque, whose tab was under the panel (dev, 2026-12-29). At that same place, and there alone,
// nothing is taken for `CHAIN_MILLISECONDS` from the closing — not from the last tap: a person who insists is heard.
//
// A MESSAGE THAT HAS JUST APPEARED IS A NEWCOMER WHEREVER THE FINGER WAS: it rises over the page like a layer, and a
// tap meant for what it covered is refused on it for `SETTLE_MILLISECONDS`.
//
// WHAT IT LEAVES ALONE. A key, a screen reader's or a switch control's activation and a script's `click()` carry no
// finger: none has a place, none is ever refused. A scroll, a swipe and a drag are never refused either; each ends
// the watch, since it is the finger itself that brought something else under it.
//
// A CONTROL THAT WOULD REFUSE THE TAP LOOKS HELD FOR EXACTLY AS LONG: « Relancer » back where another card had been
// stood at full strength and dropped a tap for 450 ms (dev, 2026-12-30). What acts and has just come under the last
// tap, and what a new message offers, are drawn held (`held-controls.ts`) until a tap on them is taken. What only
// shows something is not: a card would fade under each finger that has just closed a panel. Nor is a layer that slides
// in: its movement says it.
//
// WHAT IS REFUSED IS WIDER THAN WHAT IS DRAWN. The guard reads any marked element as the control of a place, a page's
// body included, and must: a tap there is the second of a double tap all the same. Only what a person presses is
// drawn (`pressedIn`): a whole sheet stood at half strength each time one was opened (dev, 2026-12-30).
//
// A REFUSED TAP LEAVES NO SIGN OF HAVING BEEN TAKEN. The browser wears a button `:active` under any finger, so a tap
// refused while its panel was still sliding dimmed « Retirer de la liste » and asked nothing (2026-12-27). The page's
// root says it for as long as that finger's `:active` may last (`TAP_REFUSED`), and the pressed state is not drawn
// (`styles/base.css`). It is not kept to act later: the person has seen nothing taken, and taps again.
//
// IT IS INSTALLED ON THE WINDOW, in the capture phase: before the press, the swipe and the tap registry, which all
// listen on the document, and before React's own root.
import { createAimedPress } from "./aimed-press";
import { PRESS_TOLERANCE_PIXELS } from "./press-arbitration";

/** How long a control must have been under the last tap's place before a tap there is taken. */
export const SETTLE_MILLISECONDS = 450;

/** What the page's root wears while the finger down is refused: the pressed state is not drawn. */
export const TAP_REFUSED = "data-tap-refused";

/** How close two taps at one place are for the second to go on with the first: past it, the person has looked. */
export const CHAIN_MILLISECONDS = 1000;

/** How far two taps of one gesture may land from each other: a thumb's spread, less than a control's 44 px. */
const SAME_PLACE_PIXELS = 32;

/** How late a slide's last frame may land after its own duration: what it brings then is still the slide's. */
const LATE_FRAME_MILLISECONDS = 150;

/** How often the last tap's place is looked at again. */
const LOOK_MILLISECONDS = 50;

/** For how long it is: a slow answer moves a list late. */
const WATCH_MILLISECONDS = 6000;

/** A layer that covers the page: the store's word that it is open, what it shows, and how long its slide lasts. */
type LayerSlide = { readonly open: string; readonly root: string; readonly shows?: string; readonly milliseconds: number };

/** The layers, with the slides `ui/variants/layout.ts` and `ui/variants/frame.ts` draw. */
const LAYER_SLIDES: readonly LayerSlide[] = [
  { open: "panelOpen", root: "#sheet", shows: "panelDescriptor", milliseconds: 450 },
  { open: "dialogOpen", root: '[data-part="dialog"]', milliseconds: 300 },
  { open: "drawerOpen", root: "#drawer", milliseconds: 300 },
];

/** A place on the page, in client coordinates. */
type Point = { readonly x: number; readonly y: number };

/** What stands at a place: the control itself, and what it acts on (empty when it does not say). */
export type Control = {
  readonly element: unknown;
  readonly subject: string;
  /** The title of the card it stands in, if any: which medium it acts on. */
  readonly owner?: string;
  /** Whether a tap DOES something there, rather than shows something. */
  readonly acts?: boolean;
  /** Whether it belongs to the message laid over the page. */
  readonly inMessage?: boolean;
  /** The layer it stands in, by the store's word for it, if any. */
  readonly layer?: string;
};

/** What the guard asks of the page. */
export type TapGuardPage = {
  /** The control at a place, or null where a tap acts on nothing. */
  readonly controlAt: (point: Point) => Control | null;
  /** Which page is shown: another answer is something the last tap opened. */
  readonly pageShown: () => string;
  /** A monotonic clock, in milliseconds. */
  readonly now: () => number;
};

/** The guard: what it is told, and what it answers. */
export type TapGuard = {
  /** A finger landed: whether the tap it begins is taken. */
  readonly landed: (point: Point) => boolean;
  /** The last tap's place is looked at again; false once there is nothing left to watch. */
  readonly look: () => boolean;
  /** What acts at the last tap's place and would refuse a tap now, with how long it will; null when none does. */
  readonly refusing: () => { readonly control: Control; readonly milliseconds: number } | null;
  /** How long a message just appeared still refuses a tap, in milliseconds: zero when it takes them. */
  readonly messageRefuses: () => number;
  /** A layer began to move, for so long: it opens (or shows something else), or it closes; which one, when it closes. */
  readonly layerMoves: (milliseconds: number, opens: boolean, layer?: string) => void;
  /** A message appeared over the page, or another took its place. */
  readonly messageAppears: () => void;
  /** The history went back: the page shown now is one that was left, not one a tap opened. */
  readonly wentBack: () => void;
  /** The gesture is not a tap, or a key was pressed: the last place no longer counts. */
  readonly letGo: () => void;
};

/** The last tap: its place, what stands there, when that changed, and since when it is watched. */
type LastTap = {
  readonly point: Point; readonly control: Control | null; readonly changedAt: number; readonly since: number;
  /** The control the last taken tap of this place landed on, kept while the place is empty. */
  readonly tapped: Control | null;
  /** Null until a tap at this place has been taken. */
  readonly chain: Chain | null;
};

/**
 * The taps that keep coming at one place: what the last one TAKEN landed on, the page it was on, whether a layer has
 * opened since, whether something was left since (a layer closed, the way back taken), and whether one of them has
 * acted already.
 */
type Chain = {
  readonly aimed: Control | null; readonly page: string;
  readonly layerOpened: boolean; readonly left: boolean; readonly acted: boolean;
  /** When a layer closed since that tap, or minus infinity. */
  readonly uncoveredAt: number;
};

/**
 * Whether two readings of a place found the same control, acting on the same thing.
 *
 * A control drawn again is another element with the same subject; one the drawing kept for another row is the same
 * element with another subject. A control that says no subject is told by its element alone.
 *
 * @param before The control found first.
 * @param after The control found now.
 * @returns True when a tap would do what it would have done before.
 */
function sameControl(before: Control | null, after: Control | null): boolean {
  if (before === null || after === null) return before === after;
  if (before.subject !== after.subject) return false;
  return before.element === after.element || after.subject !== "";
}

/** Whether a control is the one tapped before, come back. */
function isBack(tapped: Control | null, control: Control | null): boolean {
  return tapped !== null && sameControl(tapped, control);
}

/**
 * Whether a tap would act on something else than what the chain has just acted on.
 *
 * A CONTROL THAT KEEPS ITS PLACE AND ITS CARD IS THE SAME ONE, whatever its data say now: a switch names the side it
 * goes to next, and flips back under a second deliberate tap.
 *
 * @param before What the chain's last tap landed on.
 * @param after What stands there now.
 * @returns True when both act, and the second is another control or another medium's.
 */
function actsOnAnother(before: Control | null, after: Control | null): boolean {
  if (before?.acts !== true || after?.acts !== true) return false;
  return before.element !== after.element || before.owner !== after.owner;
}

/**
 * Creates the guard over a page.
 *
 * @param page What it asks of the page.
 * @returns The guard.
 */
export function createTapGuard(page: TapGuardPage): TapGuard {
  let last: LastTap | null = null;
  let layerMovedAt = Number.NEGATIVE_INFINITY;
  let layerStillAt = Number.NEGATIVE_INFINITY;
  let arrivedStillAt = Number.NEGATIVE_INFINITY;
  /** When each layer on its way out has gone, by its name. */
  const leaving = new Map<string, number>();
  let messageAt = Number.NEGATIVE_INFINITY;

  /**
   * When what has just changed under the last tap counts as come there.
   *
   * WHAT A LAYER'S SLIDE BRINGS CAME WITH ITS START: counted from its last frame, a panel's button would be held
   * twice, for its slide and again after it, and a tap meant 700 ms after the panel opened was refused.
   */
  function arrivedAt(now: number): number {
    return now < layerStillAt + LATE_FRAME_MILLISECONDS ? Math.min(now, layerMovedAt) : now;
  }

  function look(): boolean {
    if (last === null) return false;
    const now = page.now();
    if (now - last.since > WATCH_MILLISECONDS) {
      last = null;
      return false;
    }
    const control = page.controlAt(last.point);
    if (!sameControl(last.control, control)) {
      const back = last.control === null && isBack(last.tapped, control);
      last = { ...last, control, changedAt: back ? Number.NEGATIVE_INFINITY : arrivedAt(now) };
    }
    return true;
  }

  /** Whether a place is the last tap's. */
  function atLastPlace(point: Point): boolean {
    return last !== null && Math.hypot(point.x - last.point.x, point.y - last.point.y) <= SAME_PLACE_PIXELS;
  }

  /** Whether a tap at a place lands where the last one did, on a control that has only just come there. */
  function onNewcomer(point: Point, now: number): boolean {
    return last !== null && now - last.changedAt < SETTLE_MILLISECONDS && atLastPlace(point);
  }

  /** The chain a tap at a place goes on with; null when it starts afresh, elsewhere or after a pause. */
  function running(point: Point, now: number): Chain | null {
    return last !== null && now - last.since <= CHAIN_MILLISECONDS && atLastPlace(point) ? last.chain : null;
  }

  /**
   * What the chain becomes once a tap is taken.
   *
   * @param chain The chain it goes on with, or null.
   * @param control What the tap lands on.
   * @param now When it lands.
   * @returns The chain, or null when it refuses the tap: it lands in what a tap of the chain opened, after another
   *   one had acted, or it would act on what took the place of what the last one acted on.
   */
  function goOn(chain: Chain | null, control: Control | null, now: number): Chain | null {
    const next = { aimed: control, page: page.pageShown(), layerOpened: false, left: false, uncoveredAt: Number.NEGATIVE_INFINITY };
    if (chain === null) return { ...next, acted: false };
    if (sameControl(chain.aimed, control)) return { ...next, acted: chain.acted };
    // GOING BACK OPENS NOTHING, though the page's name changes with it: a panel that closes gives its address back,
    // and an act made on a page of its own returns to the list.
    const opened = chain.layerOpened || (next.page !== chain.page && !chain.left);
    const uncovered = now - chain.uncoveredAt < CHAIN_MILLISECONDS;
    if (!opened && uncovered && chain.aimed?.acts === true && control !== null) return null;
    if (!opened) return actsOnAnother(chain.aimed, control) ? null : { ...next, acted: true };
    return chain.acted ? null : { ...next, acted: false };
  }

  function refusing(): { control: Control; milliseconds: number } | null {
    look();
    if (last === null || last.control?.acts !== true) return null;
    const { point, control, changedAt, since, chain } = last;
    const refusedAt = (at: number) => onNewcomer(point, at) || goOn(running(point, at), control, at) === null
      || [...leaving.values()].some((goneAt) => at < goneAt);
    const now = page.now();
    // WHAT THE SLIDE OF AN ARRIVING LAYER ALONE REFUSES is said by the slide.
    if (!refusedAt(Math.max(now, arrivedStillAt))) return null;
    const ends = [changedAt + SETTLE_MILLISECONDS, since + CHAIN_MILLISECONDS + 1, (chain?.uncoveredAt ?? now) + CHAIN_MILLISECONDS, ...leaving.values()]
      .filter((end) => end > now).sort((one, other) => one - other);
    const end = ends.find((at) => !refusedAt(at)) ?? ends[ends.length - 1];
    return { control, milliseconds: end - now };
  }

  return {
    look,
    refusing,
    messageRefuses: () => Math.max(0, messageAt + SETTLE_MILLISECONDS - page.now()),
    landed: (point) => {
      look();
      const now = page.now();
      const control = page.controlAt(point);
      const chain = running(point, now);
      const after = goOn(chain, control, now);
      const onNewMessage = control?.inMessage === true && now - messageAt < SETTLE_MILLISECONDS;
      const onLeavingLayer = [...leaving].some(([layer, goneAt]) => now < goneAt && (control?.layer === layer || atLastPlace(point)));
      const taken = now >= arrivedStillAt && !onLeavingLayer && !onNewMessage && !onNewcomer(point, now) && after !== null;
      // A REFUSED TAP IS PART OF THE GESTURE: the place is as new after it as it was before, and the chain goes on
      // from the last tap that was taken.
      const before = last !== null && atLastPlace(point) ? last : null;
      const tapped = taken && control !== null ? control : before?.tapped ?? null;
      const refusedAt = before !== null && isBack(tapped, control) ? before.changedAt : now;
      last = { point, control, changedAt: taken ? Number.NEGATIVE_INFINITY : refusedAt, since: now, tapped, chain: taken ? after : chain };
      return taken;
    },
    layerMoves: (milliseconds, opens, layer = "") => {
      if (last !== null && last.chain !== null) {
        const { layerOpened, left, uncoveredAt } = last.chain;
        last = { ...last, chain: {
          ...last.chain, layerOpened: layerOpened || opens, left: left || !opens, uncoveredAt: opens ? uncoveredAt : page.now(),
        } };
      }
      layerMovedAt = page.now();
      if (opens) arrivedStillAt = Math.max(arrivedStillAt, layerMovedAt + milliseconds);
      else leaving.set(layer, layerMovedAt + milliseconds);
      layerStillAt = Math.max(layerStillAt, layerMovedAt + milliseconds);
    },
    messageAppears: () => {
      messageAt = page.now();
    },
    wentBack: () => {
      if (last !== null && last.chain !== null) last = { ...last, chain: { ...last.chain, left: true } };
    },
    letGo: () => {
      last = null;
    },
  };
}

/** What a tap can act on, beside whatever carries a verb. */
const ACTS = 'button, a, input, select, textarea, label, summary, [role="button"], [role="option"], [tabindex]';

/** What holds the controls and is none: the document, a page, a screen over it. */
const ROOM: string = 'html, body, main, [data-part="screen"]';

/** What a control's data says of its STATE rather than of what it acts on: it changes under a tap that was taken. */
const STATE_DATA = new Set(["part", "tone", "active", "open", "shown", "state", "pressing", "feedback", "actTaken", "gestureHeld", "solid", "pointerArrival"]);

/**
 * What a control's data says it acts on.
 *
 * @param element The element.
 * @returns Its data without its state, one `name=value` each.
 */
export function subjectData(element: HTMLElement): string[] {
  return Object.entries(element.dataset ?? {}).filter(([name]) => !STATE_DATA.has(name)).map(([name, value]) => `${name}=${value}`);
}

/** The verbs that show something and do nothing: a page, a panel, a screen, a tab, a filter, an order. */
const SHOWS = new Set([
  "acqtab", "cat", "clearFilter", "clearSearch", "discoverHeader", "drawer", "ep",
  "exploreClear", "exploreFilter", "exploreFilterPill", "exploreMode", "exploreSort", "exploreSortPill", "exploreYears", "fmode", "followSort",
  "followsFilterPill", "followsSortPill", "go", "journey", "lens", "libraryFilterPill", "lmode", "maintopic", "manual",
  "mediasheet", "more", "navgo", "nowFilter", "nowFilterPill", "nowSort", "nowSortPill", "openSetting", "page", "panel",
  "pill", "playbackChoose", "playbackFilter", "playbackOpen", "playbackSheet", "playbackTab", "playbackViewing",
  "profile", "qsettings", "rankingEditor", "readOn", "releases", "resolution", "retry", "searchAgain", "selmode",
  "setsort", "setting", "sort", "sortColumn", "sugmode", "sugmore", "discoverFilterPill", "discoverKind", "discoverOthers",
  "to", "todoFilter", "todoFilterPill", "todoSort", "todoSortPill",
  "topic", "trackerOpen", "trackersChoose", "trackersSee", "trackersSelector", "trackersTab",
]);

/** The controls that show something by what they are: a link, a field, a fold, the way back, a switch of views. */
const SHOWING = 'a, input, select, textarea, label, summary, [data-part="screen/back"], [data-part="view/switch"] *';

/** What a person presses. */
const PRESSED = 'button, a, input, select, textarea, summary, [role="button"], [role="option"]';

/**
 * The control a person presses at an element: itself or the one it is drawn in, and never something holding others.
 *
 * @param element The element.
 * @returns It, or null where nothing is pressed: a page, a card, a list, a placeholder.
 */
export function pressedIn(element: HTMLElement): HTMLElement | null {
  const pressed = element.closest<HTMLElement>(PRESSED);
  return pressed === null || pressed.querySelector(PRESSED) !== null ? null : pressed;
}

/** The message laid over the page (`ui/toast.tsx`). */
const MESSAGE = "#toast";

/**
 * Whether a tap on a control does something, rather than shows something.
 *
 * AN ACT UNLESS KNOWN OTHERWISE: a control nobody listed is held to a pause, where the other mistake writes twice.
 *
 * @param element The control.
 * @returns True for an act.
 */
function doesSomething(element: HTMLElement): boolean {
  return !element.matches(SHOWING) && !Object.keys(element.dataset ?? {}).some((name) => SHOWS.has(name));
}

/**
 * Reads the control an element belongs to, and what it acts on.
 *
 * THE CARD'S TITLE IS PART OF THE SUBJECT: a suggestion's card is addressed by its position in the reserve, so the
 * card that takes its place carries the very same data.
 *
 * @param target The element at a place, or null outside the page.
 * @returns The control, or null where a tap acts on nothing.
 */
function controlOf(target: Element | null): Control | null {
  let element = target as HTMLElement | null;
  while (element !== null && !element.matches(ACTS) && subjectData(element).length === 0) element = element.parentElement;
  // THE PAGE ITSELF IS NO CONTROL, though it takes the focus or says its name: a tap on its empty room acts on nothing.
  if (element === null || element.matches(ROOM)) return null;
  const title = element.closest('[data-part="card"]')?.querySelector('[data-part="card/title"]')?.textContent;
  return {
    element,
    subject: [...subjectData(element), ...(title ? [title] : [])].join("\n"),
    owner: title ?? "",
    acts: doesSomething(element),
    inMessage: element.closest(MESSAGE) !== null,
    layer: LAYER_SLIDES.find((slide) => element.closest(slide.root) !== null)?.open,
  };
}

/**
 * The one control on the page that acts on the same thing as another, drawn again since.
 *
 * @param control The control that left.
 * @returns It; null where none does, several do, or the control does not say what it acts on.
 */
function twinOf(control: Control): Control | null {
  if (control.subject === "") return null;
  const same = Array.from(document.querySelectorAll((control.element as HTMLElement).tagName), controlOf)
    .filter((other, at, all) => other?.subject === control.subject && all.findIndex((one) => one?.element === other.element) === at);
  return same.length === 1 ? same[0] : null;
}

/**
 * Whether a pointer event is an assistive technology's activation rather than a finger or a mouse.
 *
 * TalkBack and VoiceOver send a pointer that touches nothing: it has no size, or a mouse's without its pressure.
 *
 * @param event The event.
 * @returns True when no finger is behind it.
 */
function isVirtual(event: PointerEvent): boolean {
  return (event.width === 0 && event.height === 0)
    || (event.pointerType === "mouse" && event.width === 1 && event.height === 1 && event.pressure === 0);
}

/** The store's state, as the guard reads the layers off it. */
type LayerState = Readonly<Record<string, unknown>>;

/**
 * What a layer shows right now.
 *
 * @param state The store's state.
 * @param slide The layer.
 * @returns Null when it is closed, else a name that stays the same while it shows the same thing.
 */
function layerReading(state: LayerState, slide: LayerSlide): string | null {
  if (state[slide.open] !== true) return null;
  const shown = slide.shows === undefined ? null : state[slide.shows] as { address?: string; title?: string } | null;
  return shown?.address ?? shown?.title ?? "";
}

/** The controls on the page that would refuse a tap now, and for how long at least. */
export type Refusing = { readonly controls: readonly HTMLElement[]; readonly milliseconds: number };

/**
 * Installs the guard on the page, before anything else answers a tap.
 *
 * @param readState The state holding which layers are open.
 * @param followState Calls back at each change of that state.
 * @param followMessages Calls back each time a message appears over the page.
 * @param drawRefusing Told how to read what would refuse a tap now, it returns what draws it again.
 */
export function installTapGuard(
  readState: () => LayerState, followState: (changed: () => void) => void, followMessages: (appeared: () => void) => void,
  drawRefusing: (read: () => Refusing | null) => () => void = () => () => undefined,
): void {
  // THE CLOCK AND ITS TIMERS ARE TAKEN ONCE: a clock swapped under the page restarts at zero and knows none of the
  // timers already set, and a layer would never be still again.
  const now = performance.now.bind(performance);
  const repeat = window.setInterval.bind(window);
  const stopRepeating = window.clearInterval.bind(window);
  const guard = createTapGuard({
    controlAt: (point) => controlOf(document.elementFromPoint(point.x, point.y)),
    pageShown: () => window.location.pathname,
    now,
  });
  const redraw = drawRefusing(() => {
    const there = guard.refusing();
    const message = guard.messageRefuses();
    if (there === null && message === 0) return null;
    const offered = message === 0 ? [] : Array.from(document.querySelectorAll<HTMLElement>(`${MESSAGE} button`));
    const pressed = there === null ? null : pressedIn(there.control.element as HTMLElement);
    return {
      controls: pressed !== null && doesSomething(pressed) ? [pressed, ...offered] : offered,
      milliseconds: Math.min(there?.milliseconds ?? Infinity, message || Infinity),
    };
  });
  let readings = LAYER_SLIDES.map((slide) => layerReading(readState(), slide));
  followState(() => {
    const before = readings;
    readings = LAYER_SLIDES.map((slide) => layerReading(readState(), slide));
    LAYER_SLIDES.forEach((slide, at) => {
      if (readings[at] !== before[at]) guard.layerMoves(slide.milliseconds, readings[at] !== null, slide.open);
    });
  });

  followMessages(() => {
    guard.messageAppears();
    redraw();
  });

  // WHAT THE FINGER LANDED ON GETS THE CLICK, though the page is drawn again before it lifts (`aimed-press.ts`).
  const aimed = createAimedPress({
    placeOf: ({ element, owner }) => {
      if (!(element as HTMLElement).isConnected || controlOf(element as HTMLElement)?.owner !== owner) return null;
      const { x, y } = (element as HTMLElement).getBoundingClientRect();
      return { x, y };
    },
    twinOf,
    click: ({ element }) => (element as HTMLElement).click(),
    later: (run, milliseconds) => void setTimeout(run, milliseconds),
    now,
  });

  let watch = 0;
  // WHAT TAKES THE LAST TAP'S PLACE IS SEEN BEFORE IT IS PAINTED: looked for on the beat alone, it stood ready until then.
  const arrivals = typeof MutationObserver === "undefined" ? null : new MutationObserver(redraw);
  const lookAgain = () => {
    if (!guard.look()) {
      stopRepeating(watch);
      arrivals?.disconnect();
    }
    redraw();
  };
  /** The last tap's place no longer counts. */
  const letGo = () => {
    guard.letGo();
    redraw();
  };
  let landing: Point | null = null;
  let refused = false;
  /** Says on the page's root whether the press under way is refused. */
  const showRefused = (shown: boolean) => void document.documentElement.toggleAttribute(TAP_REFUSED, shown);
  /** The gesture under way is no tap: nothing of it is refused, and its place no longer counts. */
  const notATap = () => {
    landing = null;
    refused = false;
    showRefused(false);
    letGo();
    aimed.letGo();
  };
  const refuse = (event: Event) => {
    event.preventDefault();
    event.stopImmediatePropagation();
  };
  window.addEventListener("pointerdown", (event) => {
    refused = false;
    landing = null;
    showRefused(false);
    aimed.landed(null);
    if (!event.isPrimary || event.button !== 0 || isVirtual(event)) return;
    landing = { x: event.clientX, y: event.clientY };
    refused = !guard.landed(landing);
    // UNTIL THE NEXT FINGER OR KEY, not until this one lifts: a tap's `:active` is drawn for a while after it.
    showRefused(refused);
    if (!refused) aimed.landed(controlOf((event.target as Element | undefined) ?? null));
    stopRepeating(watch);
    watch = repeat(lookAgain, LOOK_MILLISECONDS);
    arrivals?.observe(document.documentElement, { subtree: true, childList: true });
    redraw();
  }, { capture: true, passive: true });
  // A FINGER THAT TRAVELS IS NOT TAPPING: what it brings under itself is what it wants there.
  window.addEventListener("pointermove", (event) => {
    if (landing !== null && Math.hypot(event.clientX - landing.x, event.clientY - landing.y) > PRESS_TOLERANCE_PIXELS) notATap();
  }, { capture: true, passive: true });
  window.addEventListener("pointercancel", notATap, { capture: true });
  window.addEventListener("pointerup", () => {
    landing = null;
    aimed.lifted();
  }, { capture: true });
  window.addEventListener("popstate", guard.wentBack, { capture: true });
  window.addEventListener("wheel", letGo, { capture: true, passive: true });
  window.addEventListener("keydown", () => {
    showRefused(false);
    letGo();
  }, { capture: true, passive: true });
  // THE PRESS ITSELF IS REFUSED TOO: it moves the focus, and a field left commits what it holds.
  window.addEventListener("mousedown", (event) => {
    if (refused) refuse(event);
  }, { capture: true });
  window.addEventListener("click", (event) => {
    // A KEY'S CLICK HAS NO COUNT, and it is never the finger's.
    if (event.detail === 0) return;
    if (refused || !aimed.clicked(controlOf((event.target as Element | undefined) ?? null))) refuse(event);
    refused = false;
  }, { capture: true });
}
