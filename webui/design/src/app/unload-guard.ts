// THE BROWSER'S OWN QUESTION before the page is reloaded or closed with something unsaved.
//
// « Retour » and the tabs ask (`app/leave-confirm.ts`); a reload lost the same edits without a word. The listener is
// held only while something waits, on the same two answers those ask from: the settings' pending edits and the
// screens' drafts. An update's own reload waits for a moment with neither (`app/calm-moment.ts`); the one a person
// asks for is held by this question like any other.
import { pendingEdits } from "../lib/pending-edits-door";
import { anyDraft, onDraftsMoved } from "../lib/screen-draft";
import type { Store } from "./store";

let held = false;
let released = false;

/** Has the browser ask before it leaves. */
function ask(event: Event): void {
  event.preventDefault();
  // THE OLDER BROWSERS read this and not `preventDefault`.
  (event as BeforeUnloadEvent).returnValue = "";
}

/** Holds or drops the listener, as something waits or not. */
function follow(): void {
  const wanted = !released && (anyDraft() || (pendingEdits()?.waiting() ?? 0) > 0);
  if (wanted === held) return;
  held = wanted;
  (wanted ? globalThis.addEventListener : globalThis.removeEventListener)("beforeunload", ask);
}

/**
 * Follows what waits unsaved. Called once, from the boot.
 *
 * @param store The store, bumped by every change of the pending edits.
 */
export function installUnloadGuard(store: Store): void {
  store.store.subscribe(follow);
  onDraftsMoved(follow);
  follow();
}

/** Lets the page go without asking: the document another account signs in to starts fresh, by design. */
export function releaseUnloadGuard(): void {
  released = true;
  follow();
}
