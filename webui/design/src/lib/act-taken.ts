// AN ACT IS SAID TAKEN AT THE TAP, and held until its outcome lands.
//
// « Clic sur validé rien ne se passe on ne sait pas si ça valide […] il faut pas donner l'impression à
// l'utilisateur que sa validation n'a pas été prise en compte » (the operator, preprod, 2026-12-26). A verb that
// writes used to say nothing between the tap and the server's answer: the control stayed as it was, a second
// tap sent the write again, and the only word came seconds later, when the answer did.
//
// So an act that writes or starts something goes through here: at the tap its control turns busy and a
// standing message says it was taken and is in progress; a second tap of the same act asks nothing; and when
// the act ends, whatever it came to, the control is given back and the standing message leaves — the act's own
// outcome sentence has normally replaced it by then.
//
// IT NAMES NO DOMAIN: the key and the words are the feature's.
import { toast } from "./shell-doors";
import type { Message } from "../ui/toast";
import { holdControl } from "./control-hold";

/** What a control wears while its act is taken: the look of `styles/base.css`. */
const TAKEN = "data-act-taken";

/** The acts taken and not yet ended, by key. */
const taken = new Set<string>();

/**
 * Whether an act is taken and not yet ended.
 *
 * @param key The act's key.
 * @returns True while it is in progress.
 */
export function actIsTaken(key: string): boolean {
  return taken.has(key);
}

/**
 * Takes an act: its control turns busy, and a standing message says it is in progress.
 *
 * @param key What names the act and its subject; a second take of the same key is refused.
 * @param words The sentence saying the act was taken and is in progress; null when the control alone says it.
 * @param control The control tapped, when the tap has one that is still on screen.
 * @returns What ends the act, to call once whatever it came to; null when the same act is already in progress.
 */
export function takeAct(key: string, words: string | null, control?: Element | null): (() => void) | null {
  if (taken.has(key)) return null;
  taken.add(key);
  // NO WORDS FOR A SWITCH: its own flip, held busy, is what says the tap was taken.
  const said: Message | null = words === null ? null : { message: words, standing: true };
  if (said !== null) toast?.show(said);
  // THE CONTROL IS HELD BY THE TAP REGISTRY'S OWN HOLD (`holdControl`): busy, and disabled where it can be — a
  // button, an input; a row or a cell carrying the verb is only marked busy. One hold, so a control the registry
  // also holds for its act's promise is drawn busy once and given back once.
  const marked = typeof control?.setAttribute === "function" ? control : null;
  const release = marked === null ? null : holdControl(marked);
  marked?.setAttribute(TAKEN, "");
  return () => {
    taken.delete(key);
    marked?.removeAttribute(TAKEN);
    release?.();
    // STILL OURS: the outcome's sentence replaced it otherwise, and that one keeps its own few seconds.
    if (said === null) return;
    const shown = toast?.read?.();
    if (shown?.shown === true && shown.message === said) toast?.hide();
  };
}

/**
 * Runs an act as taken: said in progress from now, refused a second time meanwhile, ended whatever it came to.
 *
 * @param key What names the act and its subject.
 * @param words The sentence saying the act was taken and is in progress; null when the control alone says it.
 * @param control The control tapped, if any.
 * @param act The act itself.
 * @returns When the act has ended; at once when the same act was already in progress.
 */
export async function whileTaken(
  key: string, words: string | null, control: Element | null | undefined, act: () => Promise<unknown> | unknown,
): Promise<void> {
  const end = takeAct(key, words, control);
  if (end === null) return;
  try {
    await act();
  } finally {
    end();
  }
}
