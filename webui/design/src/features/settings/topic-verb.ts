// Entering a settings rubric — an ARRIVAL, and therefore a place one can leave.
//
// Entering one used to write the rubric and call `replacePath()`, the verb D1b
// reserves for an ADJUSTMENT — a filter, an inner tab, a sort. A rubric is none of those: it is a surface the reader
// ENTERS and has to leave, which D1b rule 1 calls a deliberate arrival, and an
// arrival PUSHES. Replaced, it left Back nothing to pop, so the system gesture
// popped the PAGE.
//
// THE ADDRESS CARRIES THE RUBRIC (`rubric`, `lib/addresses.ts`), as it does Maintenance's: the entry pushed here
// reopens it on the way back and on a reload. Beside the rubrics (choice 5A of 2027-01-01) choosing one is no
// arrival: the address is replaced.
import { giveTheEntryBackFirst } from "../../lib/stacked-surface";
import { registerVerb } from "../../lib/verbs";
import { store } from "../../lib/store-access";
import { bridge, redraw, screens } from "../../lib/shell-doors";
import { addressSeam } from "../../lib/addresses";
import { navigationState } from "../../lib/navigation-entry";
import { isBeside, readFromTop, showBeside } from "../../lib/beside";
import { SETTINGS_STATE } from "./state";

/**
 * Opens one rubric.
 *
 * Args:
 *     rubric: The rubric's id, as the row spells it.
 */
function openTopic(rubric: string): void {
  if (!rubric) return;
  // The search is cleared with the same gesture the engine's branch cleared it
  // with: a rubric and a search are two answers to one question, and leaving
  // the query behind showed the rubric under a count of matches.
  SETTINGS_STATE.q = "";
  store.write({ cfgTopic: rubric });
  if (isBeside()) return showBeside();
  redraw();
  try {
    bridge.record(navigationState(), addressSeam.compose(store.read().state));
    // SAID ONLY WHEN IT REALLY PUSHED. A cold load of a rubric's address opens
    // one without an entry of its own, and a driven state opens one without
    // touching history at all; either counted would have the ladder step over
    // something that is not there.
    entryPosed();
    // AFTER THE ENTRY IS WRITTEN, which keeps the list's offset for Retour.
    readFromTop();
  } catch (error) {
    console.error("entering a settings rubric: navigation write failed", error);
  }
}

/* DECLARED AT MODULE EVALUATION, as every other verb in this tree is, and
   named once in `app/panel-contributions.ts` — the boot is where a feature's
   side effect is named whatever it is. */
registerVerb("topic", openTopic);
/* « POIDS DU CLASSEMENT »: the ranking editor, a screen under Réglages. */
registerVerb("ranking-editor", () => screens?.ranking());
/* AND THE ENTRY IS GIVEN BACK BEFORE THE PAGE CHANGES. The switch beneath was
   written against a stack of « the entry page plus at most one » and steps back
   exactly one entry; with a rubric open that step lands on the rubric's entry
   and the page never changes at all. */
const entryPosed = giveTheEntryBackFirst(
  () => Boolean(store.read().state.cfgTopic));
