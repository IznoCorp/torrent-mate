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
import { identifying, markAdded, forgetAdded } from "./add-visit";
import { answerMatch, heldMatch, journeyOfMatch } from "./plex-verbs";
import { carriedMedium, resolveMedium } from "./resolution-verbs";
import { idQuery, type IdProvider } from "./id-examples";
import { replacesHeld } from "./add-held";
import { resultAt } from "./result-at";
import { read } from "../../lib/query-client";
import type { SearchResult, SearchResults } from "./types";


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
 * Follows a result, marking it added before the layer answers and taking the
 * mark back if the layer refuses.
 *
 * Args:
 *     result: The result to follow.
 *
 * Returns:
 *     When the layer has answered.
 */
function followResult(result: SearchResult): Promise<void> {
  // The screen stays open and redraws itself from this same store bump,
  // with the result marked added and, once it is the first, the footer.
  //
  // AND THE MARK IS TAKEN BACK IF THE LAYER REFUSES. It is written here, before
  // anything is known, which is what the optimistic list beside it does; what
  // was missing is the other half — a row left wearing « ✓ Suivi » over a
  // create the layer rejected, which is a claim the interface has no right to
  // make. The act answers whether it stood, and the visit learns from it.
  markAdded(result);
  store.touch();
  return followVerbs.follow(result.title, result.kind, result.ids)
    .then((stood) => {
      if (stood) return;
      forgetAdded(result);
      store.touch();
    });
}

/**
 * Asks a source for the media an identifier names (B-691), and follows none of them.
 *
 * A NUMBER CAN NAME SEVERAL MEDIA: TMDB counts its films and its series apart, and 603 is a film to one and a series to
 * the other. The first answer was followed at the tap, so a film's number followed a series nobody had seen named.
 * What is found is shown, and the person chooses.
 *
 * Args:
 *     provider: The source chosen.
 *     id: The identifier typed, in that source's format.
 *
 * Returns:
 *     The media it names, none when the source knows no such identifier.
 */
export async function askById(provider: IdProvider, id: string): Promise<SearchResult[]> {
  return (await read<SearchResults>("/api/v1/acquisition/search/by-id", idQuery(provider, id))).results;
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
  // A FILM THE LIBRARY HOLDS IS NOT ADDED AGAIN: its panel offers the replacement, which
  // confirms first (`replace-film.ts`); this refusal holds for an add reached any other way.
  if (replacesHeld(result)) return;
  // The act lives in the result's panel, which must not stay open behind
  // the list redrawn in place.
  panel.close();
  // ALREADY FOLLOWED IS SAID, and counted nowhere: marked as added, the screen announced « 1 média ajouté » over
  // nothing that had happened.
  if (followedAlready(followActions?.all() ?? [], result) !== undefined) return sayFollowed(result.title);
  return followResult(result);
});
