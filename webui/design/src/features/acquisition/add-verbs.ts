// THE ADD SCREEN'S VERBS: a search result's act.
//
// THE ACT CARRIES THE LIST POSITION, not the title: a search can return the
// same title twice — « Star Wars : The Clone Wars » is both a film and a series
// — so the title does not identify the result.
import i18next from "i18next";
import { registerVerb } from "../../lib/verbs";
import { queueActions, type Identity } from "../../lib/queue";
import { bridge, panel, toast, redraw } from "../../lib/shell-doors";
import { store } from "../../lib/store-access";
import { addressSeam } from "../../lib/addresses";
import { entriesAbovePage } from "../../lib/navigation-entry";
import { baseTitle } from "../../lib/titles";
import { followVerbs, sayFollowed } from "./follow-verbs";
import { followActions } from "./queries";
import { followedAlready } from "./followed-already";
import { onceHeldSent } from "../../lib/query-client";
import { sayWriteHeld } from "../../lib/say-write-failure";
import { forgetAsking, identifying, isAsking, isKept, markAdded, markAsking, markKept } from "./add-visit";
import { answerMatch, heldMatch, journeyOfMatch } from "./plex-verbs";
import { carriedMedium, resolveMedium } from "./resolution-verbs";
import { replacesHeld } from "./add-held";
import { resultAt } from "./result-at";
import type { SearchResult } from "./types";


/**
 * Associates the folder the screen was opened for with the result tapped.
 *
 * The stuck folder becomes this medium and the pipeline resumes; no follow is
 * created, because that was not the request.
 *
 * ONE SETTLEMENT FOR THE ENTRIES THIS JOURNEY STACKED — the result's panel,
 * `/add` itself and the arbitration it was opened over: everything above the
 * page is given back, so the list comes back as a pick in the arbitration
 * brings it back (09-15 Q4). The count is read BEFORE the panel is closed, and
 * the panel is closed without unwinding (`close(true)`):
 * its unwind plus a second back were two backs racing in one task, and the
 * surplus pop was read as the operator's own back gesture.
 *
 * Args:
 *     result: The search result tapped.
 */
function identify(result: SearchResult): void {
  const title = result.title;
  const target = (store.read().state.resolveTarget as string | null) ?? "";
  markAdded(result);
  store.touch();
  const entries = entriesAbovePage(addressSeam.homePage, String(store.read().state.page));
  panel.close(true);
  bridge.rewind(entries);
  // A PLEX MATCH IS CORRECTED by the identity found here, sent with it.
  const medium = carriedMedium();
  if (heldMatch(target, medium) !== null) {
    void answerMatch("correct", target, { title, ids: result.ids ?? null }, journeyOfMatch(target, medium));
    return;
  }
  // THE ARBITRATION'S MEDIUM: the one the card it was opened on named, else the waiting decision's.
  // THE IDENTITY RIDES WITH THE TITLE: a title applies nothing, the decision's resolve applies the ids.
  const identity = identityOf(result);
  const answered = queueActions?.resolve(target, title, resolveMedium(), ...(identity ? [identity] : []));
  redraw();
  // « IDENTIFIÉ » IS SAID ONCE A DECISION WAS RESOLVED, never before and never otherwise: a refusal has put
  // the folder back, and a folder no decision waited on was only continued — its own sentence says so.
  void Promise.resolve(answered).then((outcome) => {
    const say = (key: string, options: Record<string, string>) => toast?.show({ message: i18next.t(key, options) });
    if (outcome === "refused") return say("verbs.acquisition.identifyRefused", { target: baseTitle(target) });
    // KEPT BY THE OUTBOX: the queue's own act has said so ([850]), and nothing is identified yet.
    if (outcome === "held") return;
    if (outcome === "continued") return say("verbs.acquisition.continuedNotIdentified", { target: baseTitle(target), title });
    say("verbs.acquisition.resolved", { choice: title });
    say("verbs.acquisition.identified", { target: baseTitle(target), title });
  });
}

/**
 * The identity a search result names, as a decision's resolve takes it.
 *
 * A film is TMDB's; a show is TVDB's first, TMDB's where TVDB gives none. It is a result a search found,
 * so its route is `search_override`.
 *
 * Args:
 *     result: The search result tapped.
 *
 * Returns:
 *     The provider and its id; undefined where the result carries no usable id.
 */
function identityOf(result: SearchResult): Identity | undefined {
  const order = result.kind === "movie" ? ["tmdb"] : ["tvdb", "tmdb"];
  for (const provider of order) {
    const providerId = Number(result.ids?.[provider]);
    if (Number.isInteger(providerId) && providerId > 0) return { provider, providerId, via: "search_override" };
  }
  return undefined;
}

/**
 * Follows a result: its row says the ask is out from the tap, and « added » once the server took it.
 *
 * Args:
 *     result: The result to follow.
 *
 * Returns:
 *     When the layer has answered.
 */
function followResult(result: SearchResult): Promise<void> {
  // The screen stays open and redraws itself from these store bumps: « en cours » at the tap, then the check
  // and the footer's count at the answer. MARKED ADDED BEFORE IT, the row wore « ✓ Ajouté » and the footer said
  // « 1 média ajouté » over a create the server could still refuse. One the outbox keeps is not counted either.
  markAsking(result);
  store.touch();
  return followVerbs.follow(result.title, result.kind, result.ids)
    .then((outcome) => {
      // NOT ON A SCREEN OPENED SINCE FOR A FOLDER: the check there says that the folder was associated.
      if (outcome === "added" && !identifying()) markAdded(result);
      if (outcome !== "held") return;
      markKept(result, true);
      onceHeldSent(() => {
        markKept(result, false);
        store.touch();
      });
    })
    .finally(() => {
      forgetAsking(result);
      store.touch();
    });
}

// THE DECLARATION RUNS AT MODULE EVALUATION, named once in
// `app/panel-contributions.ts`.
registerVerb("add", (value) => {
  const result = resultAt(value);
  if (result === undefined) return;
  if (identifying()) {
    identify(result);
    return;
  }
  // THE SAME ASK IS STILL OUT: a second tap sends nothing.
  if (isAsking(result)) return;
  // A FILM THE LIBRARY HOLDS IS NOT ADDED AGAIN: its panel offers the replacement, which
  // confirms first (`replace-film.ts`); this refusal holds for an add reached any other way.
  if (replacesHeld(result)) return;
  // The act lives in the result's panel, which must not stay open behind
  // the list redrawn in place.
  panel.close();
  // ALREADY FOLLOWED IS SAID, and counted nowhere: marked as added, the screen announced « 1 média ajouté » over
  // nothing that had happened.
  if (followedAlready(followActions?.all() ?? [], result) !== undefined) {
    // ONE THE OUTBOX KEEPS is not followed yet: the message says that it waits.
    return isKept(result) ? sayWriteHeld() : sayFollowed(result.title);
  }
  return followResult(result);
});
