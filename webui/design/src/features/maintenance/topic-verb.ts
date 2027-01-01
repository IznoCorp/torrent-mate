// Entering a maintenance rubric — B-332's shape on the second page that has
// rubrics (B-361).
//
// Found by the inventory that followed the operator's report: a real tap on
// `[data-maintopic]` wrote the rubric into the address by REPLACEMENT, drew no
// way back, and left the system Back gesture popping the page. D1b rule 1 calls
// a rubric a deliberate arrival, and an arrival pushes.
//
// THE ADDRESS ALREADY CARRIES THIS ONE. `lib/addresses.ts` declares `topic` as
// a dial of this page, writing the store's `maintTopic` — so the entry pushed
// here reopens the rubric on a reload and restores it on the way back with no
// state of its own, which is the difference between this verb and Configuration's
// (`features/settings/topic-verb.ts`, whose rubric is not addressable).
import { giveTheEntryBackFirst } from "../../lib/stacked-surface";
import { registerVerb } from "../../lib/verbs";
import { isBeside, readFromTop, showBeside } from "../../lib/beside";
import { store } from "../../lib/store-access";
import { bridge, redraw } from "../../lib/shell-doors";
import { addressSeam } from "../../lib/addresses";
import { navigationState } from "../../lib/navigation-entry";

/**
 * Opens one rubric.
 *
 * Args:
 *     rubric: The rubric's id, as the row spells it.
 */
function openTopic(rubric: string): void {
  if (!rubric) return;
  store.write({ maintTopic: rubric });
  // BESIDE THE RUBRICS it is no arrival: the address is replaced.
  if (isBeside()) return showBeside();
  redraw();
  try {
    bridge.record(
      navigationState(),
      addressSeam.compose(store.read().state),
    );
    // Only when it really pushed — see the note in `lib/stacked-surface.ts`:
    // this page's rubric is addressable, so a cold load opens one with no entry
    // of its own.
    entryPosed();
    // AFTER THE ENTRY IS WRITTEN, which keeps the list's offset for Retour.
    readFromTop();
  } catch (error) {
    console.error("entering a maintenance rubric: navigation write failed",
                  error);
  }
}

/* Declared at module evaluation, and named in `app/panel-contributions.ts`. */
registerVerb("maintopic", openTopic);
/* And the entry is given back before the page changes — see the note in
   `lib/stacked-surface.ts`; the rubric this page draws has the same shape. */
const entryPosed = giveTheEntryBackFirst(
  () => store.read().state.maintTopic != null);
