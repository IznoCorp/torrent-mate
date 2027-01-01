// THE DECK'S OWN VERBS, answered here rather than by the dying engine.
//
// A card in Découvrir asks one question and there are two answers to it: take
// it, or drop it. Taking it is the ACQUISITION's act and lives in
// `follow-verbs.ts`, because what it changes is what the operator is waiting
// for. Dropping it is the DECK's, because nothing leaves the pile anywhere
// else — and that is the whole reason the two are not in one file.
//
// WHAT MOVES IS THE READER, AND ONLY THE READER. `dismissSug` already lives in
// `discover-feed.ts`: the removal, the collapse the row is drawn for, and the
// undo that makes the gesture safe are all there. The engine's delegation
// merely called it. So this file is a declaration, not an act — the smallest
// possible shape for a verb whose body never belonged to the engine.
import i18next from "i18next";
import { registerVerb } from "../../lib/verbs";
import { dismissSug, passSug, retryMoreSug, throwDeckCard } from "./discover-feed";
import { loadMoreSuggestions, suggestions } from "./queries";
import { store } from "../../lib/store-access";
import { panel, toast } from "../../lib/shell-doors";

// THE DECLARATION RUNS AT MODULE EVALUATION and the boot names this module in
// `app/panel-contributions.ts`, for the reason that list gives itself: the
// shell stands one line under a hard block, and a contribution must cost it
// nothing.
//
// THE PANEL LEAVES FIRST, in the tap's own commit, exactly as the engine's
// branch did — and for a reason that outlives it: the card collapses where the
// panel was, so a panel still on screen while the row goes is a reader watching
// two things happen in the wrong order.
//
// THE PANEL NAMES THE CARD BY ITS ID: the reserve may have been read again while
// it stood open, and the position it was raised on would name another card.
registerVerb("dropsug", (id) => {
  panel.close();
  dismissSug((suggestions?.() ?? []).findIndex((one) => one.id === id));
});

registerVerb("passsug", (id) => {
  panel.close();
  passSug((suggestions?.() ?? []).findIndex((one) => one.id === id));
});

/**
 * What a button under the pile does to the card on top: what a swipe to its side does.
 *
 * ONLY THE CARD ON TOP ANSWERS: a second click landing before the buttons name the next card would throw it unread.
 *
 * @param id The suggestion's id.
 * @param direction Positive to reject, negative to pass.
 */
function throwTop(id: string, direction: 1 | -1): void {
  const position = (suggestions?.() ?? []).findIndex((one) => one.id === id);
  const top = document.querySelector<HTMLElement>('[data-part="deck/card"][data-depth="0"]');
  if (position >= 0 && top?.dataset.deck === String(position)) throwDeckCard(position, direction);
}

registerVerb("deck-pass", (id) => throwTop(id, -1));
registerVerb("deck-drop", (id) => throwTop(id, 1));

// « CHARGER 30 DE PLUS », AND IT NOW DOES THAT. The engine's branch wrote
// `{ sugGone: new Set(), sugOrder: null }` and re-rendered: it CLEARED what
// the operator had dismissed and reshuffled the same reserve, then announced
// « 30 suggestions de plus ». Nothing about that sentence was true of what it
// did — and the one thing an operator is entitled to expect from a feed is
// that what they threw away stays thrown away.
//
// SO THE RESERVE GROWS. The layer is asked for its next page, the page is
// appended, and every position already spoken for keeps its meaning — which
// is why nothing dismissed comes back without a step that puts it back.
//
// AND THE MESSAGE NAMES WHAT ARRIVED, never the number on the button. A page
// at the end of the reserve is smaller than a full one, and the last press
// brings nothing at all: saying « 30 de plus » there would be the engine's own
// defect wearing a working implementation.
registerVerb("sugmore", () => {
  return loadMoreSuggestions().then(
    (arrived) => {
      const total = (suggestions?.() ?? []).length;
      store.touch();
      toast?.show({
        message: arrived === 0
          ? i18next.t("verbs.deck.spent", { total })
          : i18next.t(arrived === 1 ? "verbs.deck.loadedOne" : "verbs.deck.loaded",
                      { count: arrived, total }),
      });
    },
    // A REFUSAL SAYS SO. The reserve is unchanged and the pile is exactly as
    // it was, so the honest report is that the load did not happen — not a
    // count of nothing, which reads like a spent reserve.
    () => {
      toast?.show({ message: i18next.t("verbs.deck.refused") });
    });
});

// « Réessayer » at the foot of the list and of the posters: the next page, asked again.
registerVerb("sugretry", () => retryMoreSug());
