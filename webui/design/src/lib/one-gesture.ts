// ONE GESTURE IS ONE ACT, on a control whose act changes what it does next.
//
// A PAUSE BECOMES A RESUMPTION UNDER THE FINGER. A double tap, or a second tap out of impatience, then did the act and
// its opposite: the follow was paused and resumed, and the person left believing it paused (dev, 2026-12-29). Holding
// the element tapped is not enough: the answer comes back in the middle of the gesture, or the control is drawn anew.
//
// SO THE SUBJECT IS HELD, NOT THE ELEMENT: what the control turns, whichever way it goes. A tap on it is let through
// when nothing is out for it and it has kept its meaning for a moment; any other does nothing, and what is on screen
// stays true. The person who means the opposite taps again once they have read it.
//
// IT NAMES NO DOMAIN: a subject is a string its caller makes.

/** The attribute a control writes what it turns under, when whatever answers its tap must be held: a switch. */
export const TURNS = "data-turns";

/** How long a control keeps its new meaning before a tap on it counts, in milliseconds. */
export const SETTLE_MS = 700;

/** What is known of each subject tapped: how many of its acts are out, and until when its last change is settling. */
const subjects = new Map<string, { out: number; until: number }>();

/**
 * Marks that a control has just changed meaning: a tap on it counts again after a moment.
 *
 * @param subject What it turns.
 */
export function turnedNow(subject: string): void {
  subjects.set(subject, { out: subjects.get(subject)?.out ?? 0, until: performance.now() + SETTLE_MS });
}

/**
 * Takes a tap on a control that turns, unless it belongs to the gesture before it.
 *
 * @param subject What the control turns, the same whichever way it goes.
 * @returns True when the tap is an act; false when it does nothing.
 */
export function takeGesture(subject: string): boolean {
  const known = subjects.get(subject);
  if (known !== undefined && (known.out > 0 || performance.now() < known.until)) return false;
  turnedNow(subject);
  return true;
}

/**
 * Holds a subject while its act is out, and a moment after its answer: the control may change meaning only then.
 *
 * @param subject What the control turns.
 * @param act The act, until it settles.
 */
export function holdGesture(subject: string, act: Promise<unknown>): void {
  const known = subjects.get(subject);
  subjects.set(subject, { out: (known?.out ?? 0) + 1, until: known?.until ?? 0 });
  const answered = () => {
    subjects.set(subject, { out: (subjects.get(subject)?.out ?? 1) - 1, until: 0 });
    turnedNow(subject);
  };
  void act.then(answered, answered);
}
