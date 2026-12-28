// A TAP REACHES WHAT THE FINGER LANDED ON, though the page was drawn again before it lifted.
//
// MEASURED OVER THE BUILT INTERFACE (2026-12-28), a panel drawn again under a finger that is down, as a running
// journey's event does. A line added above the acts moved the button away, and the tap reached nothing; an act that
// took the button's place received the tap meant for it (« Remettre en file » for « Corriger l'année »); and a mouse
// lost the tap each time, since a browser sends no click when what was pressed left the page.
//
// So the control is remembered from the landing to the lift. A click that arrives on another control is not that
// one's: it is given to the control pressed, wherever it stands now, and to nothing when it stands nowhere. One that
// never arrives, the control having moved or been drawn again, is given to it too. One tap is one click: whichever of
// the two comes second is refused.
//
// WHAT IT LEAVES ALONE. A control that stayed where it was and got no click had its reason: a long press, a scroll, a
// control that takes none. A finger that travelled or stayed long is no tap.
import type { Control } from "./tap-guard";

/** How long the browser's own click is waited for after the lift. */
export const CLICK_WAIT_MILLISECONDS = 60;

/** How long a finger may stay for its press to be a tap: past it, a long press answers (`press-arbitration.ts`). */
export const TAP_MILLISECONDS = 450;

/** How far a control must have gone from where it was pressed to have moved, in pixels. */
const MOVED_PIXELS = 2;

/** What following a press asks of the page. */
export type AimedPage = {
  /** Where a control's element stands now, or null once it left the page or serves another medium. */
  readonly placeOf: (control: Control) => { readonly x: number; readonly y: number } | null;
  /** The one control on the page that acts on the same thing, or null where none or several do. */
  readonly twinOf: (control: Control) => Control | null;
  /** Clicks a control, as a script does. */
  readonly click: (control: Control) => void;
  /** Runs something later. */
  readonly later: (run: () => void, milliseconds: number) => void;
  /** A monotonic clock, in milliseconds. */
  readonly now: () => number;
};

/** A press followed from its landing to its click. */
export type AimedPress = {
  /** A finger landed on a control, and its tap is taken; null where there is none to follow. */
  readonly landed: (control: Control | null) => void;
  /** It lifted. */
  readonly lifted: () => void;
  /** It is no tap. */
  readonly letGo: () => void;
  /** The browser's click arrived on a control: whether it goes on. */
  readonly clicked: (on: Control | null) => boolean;
};

/**
 * Creates what follows the presses of a page.
 *
 * @param page What it asks of the page.
 * @returns The follower.
 */
export function createAimedPress(page: AimedPage): AimedPress {
  let press: { control: Control; at: number; place: { x: number; y: number } | null } | null = null;
  // The press was given its click already: the browser's own, late, is refused.
  let given = false;

  /** Whether a control has left the place it was pressed at. */
  const moved = ({ control, place }: NonNullable<typeof press>) => {
    const now = page.placeOf(control);
    return now === null || (place !== null && Math.hypot(now.x - place.x, now.y - place.y) > MOVED_PIXELS);
  };

  /** Gives the press's click to its control, where it stands now. */
  const give = (control: Control) => {
    press = null;
    given = true;
    const standing = page.placeOf(control) === null ? page.twinOf(control) : control;
    if (standing !== null) page.click(standing);
  };

  return {
    landed: (control) => {
      given = false;
      press = control === null ? null : { control, at: page.now(), place: page.placeOf(control) };
    },
    letGo: () => {
      press = null;
    },
    lifted: () => {
      const lifting = press;
      if (lifting === null) return;
      if (page.now() - lifting.at >= TAP_MILLISECONDS) {
        press = null;
        return;
      }
      page.later(() => {
        if (press !== lifting) return;
        if (moved(lifting)) give(lifting.control);
        else press = null;
      }, CLICK_WAIT_MILLISECONDS);
    },
    clicked: (on) => {
      if (press === null) return !given;
      const { control } = press;
      // THE SAME BUTTON, whatever its data say now: a switch names the side it goes to next.
      if (on !== null && (on.element === control.element ? on.owner === control.owner
        : control.subject !== "" && on.subject === control.subject)) {
        press = null;
        return true;
      }
      // IT STAYED UNDER THE FINGER, so the pointer is what left it: a press slid off a button is given up.
      if (!moved(press)) {
        press = null;
        return true;
      }
      give(control);
      return false;
    },
  };
}
