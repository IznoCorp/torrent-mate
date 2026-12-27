// THE TAKE OF WHAT WAITS TO BE TAKEN, from a medium's panel or its card.
//
// « RÉCUPÉRÉ » IS SAID ONCE THE SERVER HAS ACCEPTED, never at the tap: over a refusal the sentence announced the exact
// thing that had not happened. The card leaves the list with the tap, the registry says the act under way, and the
// refusal is the queue's own to say (`queueActions.take`), which puts the card back.
import i18next from "i18next";
import { redraw, toast } from "../../lib/shell-doors";
import { queueActions, type TakeTarget } from "../../lib/queue";
import { baseTitle } from "../../lib/titles";

/**
 * Takes a waiting acquisition and says so once it is taken.
 *
 * @param target The follow and its card, by the ids the act carried.
 * @param title The medium's title.
 * @returns When the server has answered.
 */
export async function takeWaiting(target: TakeTarget, title: string): Promise<void> {
  const answered = queueActions?.take(target);
  redraw();
  if (await answered !== "taken") return;
  toast?.show({ message: i18next.t("verbs.acquisition.taken", { title: baseTitle(title) }) });
}
