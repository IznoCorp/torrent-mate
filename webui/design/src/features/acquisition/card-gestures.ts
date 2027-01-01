// THE TWO GESTURES DÉCOUVRIR OFFERS, bound where what they mean is known.
//
// In the LIST and on the DECK alike (the operator's Q7): a travel to the LEFT
// PASSES — the suggestion leaves, no notification, and comes round again at the
// back of the one order both views read; a travel to the RIGHT REJECTS — it
// leaves, and the notification offers « Annuler ». The deck is animated rather
// than rebuilt so the card underneath rises instead of appearing, and keeps its
// own pile here; the list is the design system's commit row, its mechanics in
// `lib/commit-swipe.ts` — what each side MEANS for a suggestion stays here, this
// feature's own business and nobody else's.
//
// THEY CLAIM THEIR AXIS in `touch-action` (`pan-y` on the row and on the deck),
// which is what keeps the browser from taking the gesture and cancelling it at
// the first pixel — the reason the pull gesture, inside the scrollport, cannot
// use the pointer path at all.
import { dismissSug, passSug, redrawFeed, throwDeckCard } from "./discover-feed";
import { installCommitSwipe } from "../../lib/commit-swipe";
import { PRESS_TOLERANCE_PIXELS } from "../../lib/press-arbitration";

/** How far a finger travels before either gesture commits to an axis. */
const AXIS_DEAD_ZONE_PIXELS = 6;

/** How much more a drag must travel to the SIDE than down to be a swipe. */
const SIDE_OVER_DOWN = 1.2;

/** How far a deck drag travels before its hint appears at all. */
const HINT_DEAD_ZONE_PIXELS = 20;

/** How far a hint goes back against its card's travel: near the card's top centre, and whole on a phone's screen. */
const HINT_HELD_PIXELS = 70;

/** Over how many further pixels the hint reaches full strength. */
const HINT_OVER_PIXELS = 70;

/** How far a DECK card must travel to leave the pile. */
const DECK_TRAVEL_PIXELS = 88;

/** How many pixels of travel turn the deck card by one degree. */
const DECK_PIXELS_A_DEGREE = 26;

/** The class a card being dragged carries — `ui/variants/card.ts` reads it. */
const DRAG_MARK = "dragging";

const WRAP = '[data-part="suggestion/wrap"]';
const DECK_CARD = '[data-part="deck/card"]';

type Drag = {
  /** The element the finger landed in — the deck card itself. */
  held: HTMLElement;
  card: HTMLElement;
  x: number;
  y: number;
  axis: "x" | "y" | null;
  offset: number;
};

/**
 * Reads the axis a drag has committed to, the first time it travels far enough.
 *
 * @param drag The drag in flight.
 * @param deltaX How far the finger has travelled across.
 * @param deltaY How far it has travelled down.
 * @returns Whether the drag is a horizontal one, and may be drawn.
 */
function takesTheAxis(drag: Drag, deltaX: number, deltaY: number): boolean {
  if (drag.axis === null) {
    if (Math.abs(deltaX) < AXIS_DEAD_ZONE_PIXELS && Math.abs(deltaY) < AXIS_DEAD_ZONE_PIXELS)
      return false;
    drag.axis = Math.abs(deltaX) > Math.abs(deltaY) * SIDE_OVER_DOWN ? "x" : "y";
    if (drag.axis === "x") drag.card.classList.add(DRAG_MARK);
  }
  return drag.axis === "x";
}

/**
 * Binds the two swipes Découvrir offers, inside one element.
 *
 * @param frame The element the surfaces are drawn inside.
 */
export function installDiscoverSwipe(frame: HTMLElement): void {
  let deckDrag: Drag | null = null;
  // Whether the gesture just released dragged a card: its click, which a mouse sends, is not a tap.
  let dragged = false;

  // THE LIST: the design system's commit row, each side meaning what it means here.
  installCommitSwipe(frame, {
    rows: WRAP,
    onLeft: (row) => passSug(Number(row.dataset.dismissable)),
    onRight: (row) => dismissSug(Number(row.dataset.dismissable)),
  });

  frame.addEventListener(
    "pointerdown",
    (event) => {
      dragged = false;
      const target = event.target as HTMLElement;
      const deckCard = target.closest?.(DECK_CARD);
      if (deckCard instanceof HTMLElement && event.isPrimary)
        deckDrag = {
          held: deckCard,
          card: deckCard,
          x: event.clientX,
          y: event.clientY,
          axis: null,
          offset: 0,
        };
    },
    { passive: true },
  );

  frame.addEventListener(
    "pointermove",
    (event) => {
      if (!deckDrag) return;
      const deltaX = event.clientX - deckDrag.x;
      const deltaY = event.clientY - deckDrag.y;
      if (!takesTheAxis(deckDrag, deltaX, deltaY)) return;
      deckDrag.offset = deltaX;
      // The card TURNS as it travels, so what leaves the pile reads as a card
      // being pulled off a deck rather than a panel sliding.
      deckDrag.card.style.transform =
        `translateX(${deltaX}px) rotate(${deltaX / DECK_PIXELS_A_DEGREE}deg)`;
      /* THE TWO HINTS ARE READ BY THEIR OWN CLASSES, and that is not a lapse:
         `deckHint` (this feature's `variants.ts`) paints `dhint` with `l` and
         `r` for the sides, and this module is the same feature reading its own
         drawing. Nothing crosses a layer here. */
      const left = deckDrag.card.querySelector(".dhint.l");
      const right = deckDrag.card.querySelector(".dhint.r");
      /* ONE HINT AT A TIME, and it appears only once the travel is past the
         dead zone: a hint fading in under 20px of movement reads as a flicker
         rather than an answer. The other side is cleared outright, so a drag
         that changes its mind never shows both verbs. */
      const shown = String(
        Math.min(1, Math.max(0, (Math.abs(deltaX) - HINT_DEAD_ZONE_PIXELS) / HINT_OVER_PIXELS)),
      );
      // READ WHILE THE CARD LEAVES (operator, 2027-01-01): carried off with it, the word was out of the screen as it showed.
      const back = -Math.max(-HINT_HELD_PIXELS, Math.min(HINT_HELD_PIXELS, deltaX));
      for (const [hint, said] of [[left, deltaX < 0], [right, deltaX > 0]] as const) {
        if (!(hint instanceof HTMLElement)) continue;
        hint.style.opacity = said ? shown : "0";
        hint.style.transform = `translateX(calc(-50% + ${back}px))`;
      }
    },
    { passive: true },
  );

  const releaseDeck = (taken: boolean): void => {
    if (!deckDrag) return;
    const released = deckDrag;
    deckDrag = null;
    released.card.classList.remove(DRAG_MARK);
    if (released.axis !== "x") return;
    const position = Number(released.card.dataset.deck);
    // A THUMB'S DRIFT IS STILL A TAP, the press arbitration's own measure.
    dragged = Math.abs(released.offset) > PRESS_TOLERANCE_PIXELS;
    // A GESTURE THE BROWSER TOOK BACK decides nothing: it was scrolling the card's words.
    if (!taken && Math.abs(released.offset) > DECK_TRAVEL_PIXELS) {
      // THE PILE IS ANIMATED, NOT REBUILT: the card underneath rises rather than appears.
      throwDeckCard(position, released.offset > 0 ? 1 : -1);
      return;
    }
    released.card.style.transform = "";
    released.card
      .querySelectorAll(".dhint")
      .forEach((hint) => ((hint as HTMLElement).style.opacity = "0"));
  };

  window.addEventListener("pointerup", () => releaseDeck(false));
  window.addEventListener("pointercancel", () => releaseDeck(true));

  /* THE CLICK THAT ENDS A DRAG IS NOT A TAP: it would open the sheet of the card just thrown. On the WINDOW, whose
     capture runs before the tap registry's on the document. A keyboard's click (`detail` 0) is never one. */
  window.addEventListener("click", (event) => {
    if (!dragged || event.detail === 0) return;
    dragged = false;
    event.preventDefault();
    event.stopImmediatePropagation();
  }, { capture: true });
}
