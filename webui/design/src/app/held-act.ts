// A held act says it is held (row 836, L5): the ONE seam where the outbox takes an act words the message after it.
//
// THE OUTBOX KNOWS NO VERB, and no verb has to remember to say « held ». When the outbox keeps a mutation
// (`holdBack`), it notes it here; the next message the act's caller shows — its done sentence, said once the
// answer came back HELD — is said in the one held sentence instead, its undo kept. The optimistic state the
// caller drew stays as it is: only the words change, from « done » to « will leave when the server answers ».
//
// THE NOTE IS CONSUMED BY ONE MESSAGE, AND EXPIRES. A caller that says nothing when held (the banner already
// says an action waits) leaves the note unread; a message shown long after, about something else, is not
// worded as held.
import i18next from "i18next";
import type { Message } from "../ui/toast";

// How long after the outbox took an act its caller's message is still that act's, in milliseconds: the caller
// speaks as soon as `send()` answers, a few microtasks after the hold.
const HELD_ACT_WINDOW_MS = 2000;

// When the outbox last took an act and no message has said it yet; null when none waits to be said.
let heldAt: number | null = null;

/**
 * Notes that the outbox has just taken an act.
 *
 * @param now The moment, from the page's monotonic clock.
 */
export function noteHeldAct(now: number = performance.now()): void {
  heldAt = now;
}

/**
 * The message as it is shown: the held sentence in place of its words when it follows an act the outbox took.
 *
 * @param descriptor The message the caller said.
 * @param now The moment it is shown, from the page's monotonic clock.
 * @returns The same message, or the held sentence with the caller's undo.
 */
export function heldWording(descriptor: Message, now: number = performance.now()): Message {
  if (heldAt === null) return descriptor;
  const recent = now - heldAt <= HELD_ACT_WINDOW_MS;
  heldAt = null;
  return recent && !saysHeld(descriptor.message) ? { ...descriptor, message: i18next.t("verbs.heldAct") } : descriptor;
}

// A held sentence of the catalogue: a word whose key is named for it (`held`, `seasonHeld`, `heldToast`…).
const HELD_KEY = /held/i;
// A word's interpolation, which a said sentence carries filled.
const VARIABLE = /\\\{\\\{\w+\\\}\\\}/g;

/**
 * Whether a message is already one of the catalogue's held sentences, which a caller said itself and is kept.
 *
 * @param message The message said.
 * @returns True when it reads as a held word of the interface's language, its variables filled.
 */
function saysHeld(message: string): boolean {
  const words: string[] = [];
  const walk = (node: unknown, key: string) => {
    if (typeof node === "string") {
      if (HELD_KEY.test(key)) words.push(node);
    } else if (node !== null && typeof node === "object")
      for (const [child, value] of Object.entries(node)) walk(value, child);
  };
  walk(i18next.getResourceBundle(i18next.language, "translation"), "");
  return words.some((word) => new RegExp(`^${word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(VARIABLE, ".+")}$`).test(message));
}
