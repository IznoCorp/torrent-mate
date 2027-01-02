// « D'autres suggestions », and the pull at the top of Découvrir: the reader asks for other titles.
//
// WHAT WAS IN FRONT OF THEM GOES BEHIND what was not shown yet, for their account
// alone: the server keeps the marks, so another device reads the same order, and
// asks no provider. Nothing is rejected. Only this gesture moves the deck: a
// re-read of it, whatever raised it, gives the same order back.
import i18next from "i18next";
import { refusalWords } from "../../lib/refusal";
import { redraw, toast } from "../../lib/shell-doors";
import { store } from "../../lib/store-access";
import { registerVerb } from "../../lib/verbs";
import { restartFeed } from "./discover-feed";
import { discoverKindInForce, isListApart } from "./discover-kind";
import { restartReserve, suggestions } from "./queries";
import { sendVerb } from "./verb-outcome";

const ADDRESS = "/api/v1/acquisition/suggestions/others";

/**
 * Shows other titles than those in front of the reader, filter kept.
 *
 * THE GESTURE IS ANSWERED AT ONCE: the loading face stands until the new hand is read.
 *
 * @returns What there is to say of it, empty when the new cards say it themselves.
 */
export async function turnDeck(): Promise<string> {
  const state = store.read().state;
  // A LIST APART HAS NO OTHERS: a pull reads it again.
  if (isListApart(discoverKindInForce(state))) {
    restartFeed();
    await restartReserve();
    redraw();
    return "";
  }
  const shown = (suggestions?.() ?? []).slice(0, state.sugCount as number).map((one) => one.id);
  if (state.sugTurning || shown.length === 0) return "";
  restartFeed();
  store.write({ sugTurning: true });
  redraw();
  const kind = discoverKindInForce(state);
  const sent = await sendVerb<{ restarted: boolean }>("POST", ADDRESS, { shown, ...(kind === "all" ? {} : { kind }) });
  if (sent.kind !== "done") {
    store.write({ sugTurning: false });
    redraw();
    return sent.kind === "refused"
      ? refusalWords(sent.failure, "discover.othersRefused") : i18next.t("discover.othersRefused");
  }
  // THE PLACES HELD were places in the order being left.
  restartFeed();
  store.write({ sugGone: new Set(), sugOrder: null });
  await restartReserve();
  store.write({ sugTurning: false });
  const port = document.getElementById("port");
  if (port !== null) port.scrollTop = 0;
  redraw();
  return sent.answer?.restarted ? i18next.t("discover.restarted") : "";
}

/**
 * The same gesture as a pull makes it: only over Découvrir.
 *
 * @returns The turn under way, or null where another surface is shown.
 */
export function turnShownDeck(): Promise<string> | null {
  return document.querySelector("[data-discover-header]") === null ? null : turnDeck();
}

registerVerb("discover-others", () => {
  void turnDeck().then((said) => {
    if (said) toast?.show({ message: said });
  });
});
