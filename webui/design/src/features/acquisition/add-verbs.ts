// THE ADD SCREEN'S VERBS: a search result's act, and the replacement it may
// ask to confirm.
//
// THE ACT CARRIES THE LIST POSITION, not the title: a search can return the
// same title twice — « Star Wars : The Clone Wars » is both a film and a series
// — so the title does not identify the result.
import i18next from "i18next";
import { registerVerb } from "../../lib/verbs";
import { queueActions, type Identity } from "../../lib/queue";
import { bridge, dialog, panel, toast, redraw } from "../../lib/shell-doors";
import { store } from "../../lib/store-access";
import { addressSeam } from "../../lib/addresses";
import { entriesAbovePage } from "../../lib/navigation-entry";
import { baseTitle } from "../../lib/titles";
import { followVerbs } from "./follow-verbs";
import { searchResults } from "./search-queries";
import { identifying, markAdded, forgetAdded } from "./add-visit";
import { answerMatch, heldMatch } from "./plex-verbs";
import { resolveMedium } from "./resolution-verbs";
import { idQuery, type IdProvider } from "./id-examples";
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
  if (heldMatch(target) !== null) {
    void answerMatch("correct", target, { title, ids: result.ids ?? null });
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
 * Asks before an acquisition replaces a medium already in the library.
 *
 * Args:
 *     index: The result's position, carried by the confirmation's own act.
 *     title: The result's title.
 *     isMovie: Whether the result is a film, which names it in the question.
 */
function askBeforeReplace(index: number, title: string, isMovie: boolean): void {
  const say = (key: string, options?: Record<string, string>) =>
    i18next.t(`verbs.acquisition.${key}`, options);
  dialog?.open({
    heading: say("replaceHeading", { title }),
    body: [
      {
        type: "paragraph",
        runs: [
          { text: say(isMovie ? "replaceMovieOwned" : "replaceMediumOwned") },
          { text: say("replaceEmphasis"), strong: true },
          { text: say("replaceAfter") },
        ],
      },
    ],
    actions: [
      { text: say("replace"), tone: "danger", target: { "data-confirmadd": String(index) } },
      { text: say("replaceCancel"), tone: "ghost", dismiss: true },
    ],
  });
}

/**
 * Follows a result, marking it added before the layer answers and taking the
 * mark back if the layer refuses.
 *
 * Args:
 *     result: The result to follow.
 */
function followResult(result: SearchResult): void {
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
  void followVerbs.follow(result.title, result.kind, result.ids)
    .then((stood) => {
      if (stood) return;
      forgetAdded(result);
      store.touch();
    });
}

/** What an identifier typed came to: added, known to no source, or already owned. */
export type IdOutcome = { kind: "added" } | { kind: "missing" } | { kind: "owned"; title: string };

/**
 * Adds the medium a source knows under an identifier (B-691).
 *
 * The provider search is asked for the identifier; the medium it answers is followed
 * as a tapped result is — or identifies the folder, when the screen was opened
 * for one. A medium already owned is not replaced from here: a replacement is
 * confirmed on its own row, which a search by its title draws.
 *
 * Args:
 *     provider: The source chosen.
 *     id: The identifier typed, in that source's format.
 *
 * Returns:
 *     What the identifier came to.
 */
export async function addById(provider: IdProvider, id: string): Promise<IdOutcome> {
  const answer = await read<SearchResults>("/api/v1/acquisition/search/by-id", idQuery(provider, id));
  const result = answer.results[0];
  if (result === undefined) return { kind: "missing" };
  if (identifying()) {
    identify(result);
    return { kind: "added" };
  }
  if (result.owned) return { kind: "owned", title: result.title };
  followResult(result);
  return { kind: "added" };
}

// THE DECLARATION RUNS AT MODULE EVALUATION, named once in
// `app/panel-contributions.ts`.
registerVerb("add", (value) => {
  const index = Number(value);
  const result = searchResults?.().results[index];
  if (result === undefined) return;
  if (identifying()) {
    identify(result);
    return;
  }
  // The act lives in the result's panel, which must not stay open behind
  // what comes next — the confirmation, or the list redrawn in place.
  panel.close();
  if (result.owned) {
    askBeforeReplace(index, result.title, result.kind === "movie");
    return;
  }
  followResult(result);
});
registerVerb("confirmadd", (value) => {
  const result = searchResults?.().results[Number(value)];
  if (result !== undefined) markAdded(result);
  store.touch();
  dialog?.close();
  toast?.show({ message: i18next.t("verbs.acquisition.replacementQueued") });
});
