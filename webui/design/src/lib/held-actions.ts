// A send held back for the undo window of the message that announced it.
//
// WHY A SEND WAITS AT ALL. A gesture can be wrong, and the message answering it
// offers « Annuler » for a few seconds. When the layer has no operation that
// puts an act back — a resolve has none today — an undo is honest only while
// the act has not left. So the act is drawn at once, in the cache, and its send
// is held until the window closes; the undo puts the drawing back, and the send
// never leaves.
//
// IT KNOWS NO SUBJECT. What is held is a key, a scope and the verbs the caller
// writes: send the act, forget it, put its drawing back, draw it again. Which lists an act
// touches is the caller's knowledge, never this module's.
//
// AN ACT SAID TAKEN IS NEVER LOST. The window ends early when the page is hidden, left or
// reloaded, or the session is closed: every held send leaves then. What a page killed with
// no event at all held is the caller's to have kept on disk from the tap (`keepWrite`).
//
// NO ACT THAT DELETES IS HELD HERE: it asks before, and leaves at its confirmation. A delay ending
// behind a hidden page would delete what nobody saw deleted (`keepWrite` refuses one).

/** One act drawn at once, whose send waits. */
export type HeldAction = {
  /** What the act is about. A second act on the same key replaces the first. */
  key: string;
  /** The world it was drawn in. */
  scope: string;
  /** Sends the act: its window has closed with no undo, or the page is being hidden or left (`leaving`). */
  send: (leaving: boolean) => Promise<void>;
  /** Forgets the act, never sent: undone, or replaced by a later one. */
  drop: () => void;
  /** Puts back what the act drew, when it is undone. */
  putBack: () => void;
  /** Draws the act again over a fresher answer that no longer shows it. */
  drawAgain: () => void;
};

/** The held sends of one caller. */
export type HeldActions = {
  /** Holds an act's send for the window, and answers its undo: true when it was undone, false once it has left. */
  hold: (act: HeldAction) => () => boolean;
  /** Draws every act held in a scope again, over a fresh answer. */
  drawAgain: (scope: string) => void;
  /** Sends every held act now. */
  sendNow: (leaving: boolean) => Promise<void>;
};

const callers = new Set<HeldActions>();

/**
 * Creates the held acts of one caller, and the window their sends wait for.
 *
 * @param windowMilliseconds How long a send waits. At least the life of the
 *   message that offers the undo, or the undo outlives what it can undo.
 * @returns Its verbs.
 */
export function createHeldActions(windowMilliseconds: number): HeldActions {
  const held = new Map<string, { act: HeldAction; timer: number }>();
  const release = (key: string) => {
    const entry = held.get(key);
    if (entry !== undefined) window.clearTimeout(entry.timer);
    held.delete(key);
    return entry?.act;
  };
  const caller: HeldActions = {
    hold: (act) => {
      release(act.key)?.drop();
      const timer = window.setTimeout(() => {
        held.delete(act.key);
        void act.send(false);
      }, windowMilliseconds);
      held.set(act.key, { act, timer });
      // AN UNDO THAT COMES LATE DOES NOTHING, and says so. Once the send has left, or once a
      // second act on the same key has replaced this one, putting the drawing
      // back would draw a state the layer no longer holds.
      return () => {
        if (held.get(act.key)?.timer !== timer) return false;
        release(act.key);
        act.drop();
        act.putBack();
        return true;
      };
    },
    drawAgain: (scope) => {
      for (const { act } of held.values()) {
        if (act.scope === scope) act.drawAgain();
      }
    },
    sendNow: async (leaving) => {
      await Promise.all([...held.keys()].map((key) => release(key)?.send(leaving)));
    },
  };
  callers.add(caller);
  return caller;
}

/** How long a sign-out waits for the held acts it sends. */
const SESSION_END_WAIT_MS = 3_000;

/**
 * Sends every held act before the session that made them ends: after it, each would be refused, or leave in the name
 * of whoever signs in next.
 *
 * @returns When they were answered, or the bound has passed.
 */
export async function sendHeldActs(): Promise<void> {
  await Promise.race([
    Promise.all([...callers].map((caller) => caller.sendNow(false))),
    new Promise((resume) => setTimeout(resume, SESSION_END_WAIT_MS)),
  ]);
}

/**
 * Sends every held act when the page is hidden, left or reloaded.
 *
 * `visibilitychange` FIRST: it is the last event a phone is sure to give an application it will kill. `pagehide`
 * covers the page left while it is seen.
 *
 * @param page The document.
 * @param view Its window.
 */
export function installHeldDeparture(
  page: Pick<Document, "visibilityState" | "addEventListener">, view: Pick<Window, "addEventListener">,
): void {
  const leave = () => callers.forEach((caller) => void caller.sendNow(true));
  page.addEventListener("visibilitychange", () => {
    if (page.visibilityState === "hidden") leave();
  });
  view.addEventListener("pagehide", leave);
}
