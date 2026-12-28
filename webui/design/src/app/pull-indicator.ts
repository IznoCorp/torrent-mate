// THE PULL'S INDICATOR — what a completed pull MEANS, drawn by the frame.
//
// The GESTURE is `lib/pull-gesture.ts`'s: the axis decision, the edge dead zone,
// the damping and the arming distance are vocabulary, and vocabulary knows
// nothing of what refreshes. What is here is the other half — the indicator
// opening under the finger, the spinner while the refresh is in flight, and the
// message that says it happened. It is the FRAME's because the indicator is the
// frame's own affordance, sitting above every page and belonging to none.
//
// THE REFRESH IS A READ: an armed release asks every query the page is showing
// again, the indicator stays open for as long as that takes, and the message
// comes once it has closed (B-331). A fixed delay knew nothing of the refresh
// it stood for: the message was said over an indicator still open.
//
// AND THE WHEEL IS SEEN TURNING (B-553). A re-read answered in a few
// milliseconds closed the indicator before its wheel had moved, so the loader
// « did not turn ». It stays open for the LATER of the refresh's answer and one
// loop of the wheel — the loop read from the drawing, never typed here.
import i18next from "i18next";
import { installPullGesture } from "../lib/pull-gesture";
import { toast } from "../lib/shell-doors";

/** How tall the indicator stands while the refresh is in flight. */
const LOADING_HEIGHT_PIXELS = 44;

/** The two states the indicator carries while a pull is being answered. */
const ARMED_MARK = "armed";
const LOADING_MARK = "loading";

let refreshing = false;
// Which refresh the indicator is answering: a reset or a newer pull makes an
// older refresh's answer arrive for nobody.
let generation = 0;

/**
 * Puts the indicator back to rest, a refresh in flight included.
 *
 * A REFRESH OUTLIVES A CHANGE OF STATE, and the indicator's classes are not part
 * of the state object, so without this a measurement inherits the spinner of the
 * one before it — which is exactly how a first pass at this gesture reported it
 * working on half the surfaces and broken on the other half, in alternation.
 *
 * IT REMOVES THE TWO STATE CLASSES RATHER THAN THE CLASS LIST (ruling 59). The
 * engine wrote `ptr.className = "ptr"` here, which took every utility the
 * markup paints with it — which is why the indicator's own states had to be
 * read on the SPINNER inside it rather than on the indicator. Nothing is
 * erased now, so a utility written on the indicator survives a reset.
 *
 * @param indicator The indicator element, when the document has one.
 * @param reset What puts the gesture itself back.
 * @returns True, so a driver can await it like any other verb.
 */
function putBackToRest(indicator: HTMLElement | null, reset: () => void): boolean {
  generation += 1;
  refreshing = false;
  reset();
  if (indicator) {
    indicator.classList.remove(LOADING_MARK, ARMED_MARK);
    indicator.style.height = "0px";
    indicator.style.transition = "";
  }
  return true;
}

/** Puts the indicator and the gesture back at rest — the harness driver's verb. */
export let resetPullIndicator: (() => boolean) | undefined;

/**
 * Draws the indicator for the pull gesture, on one scrollport.
 *
 * @param port The scrolling element the gesture is read on.
 * @param indicator The indicator drawn above it.
 * @param refresh What an armed pull asks again; the indicator stays open until
 *     it settles. Handed in rather than imported: the query client imports the
 *     outbox, and a module cycle through this file moved the queue's own boot.
 */
export function installPullIndicator(
  port: HTMLElement,
  indicator: HTMLElement | null,
  refresh: () => Promise<unknown>,
): void {
  const gesture = installPullGesture({
    port,
    /* THE SURFACES THAT OWN A DRAG IN EVERY DIRECTION are excluded, or the
       pull fires beside them and the page navigates away mid-drag. They are
       named by the classes their own drawing paints, which is what the engine
       read too: these move with that drawing, not with this gesture.
       A SWIPE ROW IS NOT ONE OF THEM: it claims a drag only when it goes to the
       side, and the pull only when it goes down from the top, so the two never
       answer the same drag — and a list made of swipe rows must still pull. */
    isExcluded: (target) =>
      !!(
        target.closest?.(".commitrow") ||
        target.closest?.(".deck") ||
        target.closest?.(".pillscroll") ||
        // The rail beside a long list: a thumb going down it is choosing a letter.
        target.closest?.('[data-part="scroll-index"]')
      ),
    onPull: (pulled, armed) => {
      if (refreshing || !indicator) return;
      indicator.style.height = pulled + "px";
      indicator.style.transition = "none";
      indicator.classList.toggle(ARMED_MARK, armed);
    },
    onRelease: (armed) => {
      if (!indicator) return;
      indicator.style.transition = "";
      if (armed && !refreshing) {
        refreshing = true;
        indicator.classList.add(LOADING_MARK);
        indicator.style.height = `${LOADING_HEIGHT_PIXELS}px`;
        const currentPull = ++generation;
        const turnIcon = indicator.firstElementChild;
        const oneTurn = turnIcon ? parseFloat(getComputedStyle(turnIcon).animationDuration) * 1000 || 0 : 0;
        const oneTurnShown = new Promise((resolve) => window.setTimeout(resolve, oneTurn));
        void Promise.all([Promise.resolve(refresh()).catch(() => undefined), oneTurnShown])
          .then(() => {
            if (currentPull !== generation) return;
            refreshing = false;
            indicator.classList.remove(LOADING_MARK, ARMED_MARK);
            indicator.style.height = "0px";
            // The message once the indicator HAS closed: after its own height
            // transition, read from the drawing, which reduced motion sets to 0.
            const closing = parseFloat(getComputedStyle(indicator).transitionDuration) * 1000 || 0;
            window.setTimeout(() => {
              if (currentPull === generation) toast?.show({ message: i18next.t("message.refreshed") });
            }, closing);
          });
      } else {
        indicator.style.height = "0px";
        indicator.classList.remove(ARMED_MARK);
      }
    },
  });
  resetPullIndicator = () => putBackToRest(indicator, () => gesture.reset());
}
