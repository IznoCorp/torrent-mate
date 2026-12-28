// THE ACQUISITION'S VERBS, declared to the tap registry.
//
// The page's tabs, the follows list's layout (its pills are
// `follows-pill-verbs.ts`'s), the discover surface's mode and its TMDB connection, and the acts the acquisition panels offer — a
// followed medium's primary act, an incomplete series' completion, the watch's
// run, the journey and the « more » panel. Each was a branch of the document's
// delegation; each is answered here, where what it acts on is known.
//
// THE DECLARATION RUNS AT MODULE EVALUATION, named once in
// `app/panel-contributions.ts`, like its neighbours `follow-verbs.ts` and
// `deck-verbs.ts`.
//
// THE PAGE IS REDRAWN THROUGH `redraw()`, the way every
// verb that still shares its page with the engine's drawing redraws it
// (`features/acquisition/resolution-verbs.ts` is the precedent).
import { landingTab, rememberTab } from "./tab-memory";
import { takeWaiting } from "./take-waiting";
import { dialParts, landOnCard, staysOn } from "./landing";
import i18next from "i18next";
import { registerVerb } from "../../lib/verbs";
import { followSegment } from "../../lib/follow-key";
import { fly } from "../../lib/acts-in-flight";
import { idOn } from "../../lib/act-ids";
import { refusalWords } from "../../lib/refusal";
import { sendVerb } from "./verb-outcome";
import { runSettled } from "./run-settled";
import { read, sharedQueryClient } from "../../lib/query-client";
import type { components } from "../../contract/types";
import { queueActions } from "../../lib/queue";
import { fillLandingDoor, followLink, panel, replaceAddress, toast, redraw } from "../../lib/shell-doors";
import { store } from "../../lib/store-access";
import { baseTitle } from "../../lib/titles";
import { settleSwipeRow } from "./follow-verbs";

/* THE PAGE'S SELECTORS. A TAB IS A SETTING OF THE PAGE, so its address
   REPLACES the entry it is on and the list starts again from the top; a
   layout changes what the list shows and writes no address at all. */
registerVerb("acqtab", (tab) => {
  rememberTab(tab);
  store.write({ acqTab: tab });
  const port = document.getElementById("port");
  if (port !== null) port.scrollTop = 0;
  redraw();
  replaceAddress?.();
});
registerVerb("fmode", (mode) => {
  store.write({ followMode: mode });
  redraw();
});
registerVerb("sugmode", (mode) => {
  store.write({ sugMode: mode });
  redraw();
});
registerVerb("tmdb", () => {
  store.write({ tmdb: true });
  redraw();
  toast?.show({ message: i18next.t("verbs.acquisition.tmdbConnected") });
});

/* THE PANELS' ACTS. The primary act closes the panel and acts in the same
   tap. Its value is `<title>|<status>`: a medium waiting to be taken is taken,
   any other is searched for. IT ACTS ON THE FOLLOW'S KEY it carries beside the
   title (served-state P1), and is refused, said, where it carries none. */
registerVerb("sheetprim", (value, element) => {
  const [title, status] = value.split("|");
  panel.close();
  const key = idOn(element, "followKey");
  if (key === null) return void toast?.show({ message: i18next.t("verbs.acquisition.refused") });
  if (status === "to_grab") {
    return takeWaiting({ followKey: key, acquisitionId: idOn(element, "acquisitionId") }, title);
  }
  return searchNow(title, key);
});

type RunDetail = components["schemas"]["RunDetail"];

/** What a search leaves behind, read afterwards: the follow's card and the release picker. */
const SEARCH_RESULTS_READ_FROM = [["/api/v1/acquisition/followed"], ["/api/v1/acquisition/releases"]];

/**
 * Asks a search for one follow now, and says it is « en file ».
 *
 * THE SEARCH IS QUEUED, LIKE THE GRAB (operator ruling O-6 B): the answer carries no result. What the
 * search finds arrives on the follow and in the release picker, so both reads are marked stale once its
 * run has settled — not at the answer, when the search has not run. A search the outbox holds, the layer refuses or the network loses is said in its own words, never
 * thrown. Announcing a search nothing sent was the promise of a result no surface drew.
 *
 * @param title The follow's title, for the words said of it.
 * @param key The follow's key (K3-G1), as its act carried it.
 */
async function searchNow(title: string, key: string): Promise<void> {
  // ONE ASK AT A TIME FOR ONE FOLLOW: a second tap while the first is out asks nothing.
  await fly(`search:${key}`, "", () => askSearch(title, key));
}

/**
 * The ask itself, and what the server answered, said.
 *
 * @param title The follow's title.
 * @param key The follow's key.
 */
async function askSearch(title: string, key: string): Promise<void> {
  const sent = await sendVerb<{ queued: boolean; runUid: string }>(
    "POST", `/api/v1/acquisition/followed/${followSegment(key)}/search`);
  // HELD: the outbox keeps the search, nothing was queued, and nothing is announced as queued.
  if (sent.kind === "held") return void toast?.show({ message: i18next.t("verbs.acquisition.held") });
  if (sent.kind === "refused") return void toast?.show({ message: refusalWords(sent.failure, "verbs.acquisition.refused") });
  if (sent.kind === "failed") return void toast?.show({ message: i18next.t("verbs.acquisition.failed") });
  toast?.show({ message: i18next.t("verbs.acquisition.searchQueued", { title: baseTitle(title) }) });
  if (sent.answer !== undefined) void readResultsOnceSettled(sent.answer.runUid).then(() => saySearched(sent.answer?.runUid ?? "", title));
}

/**
 * Says what a settled search really asked, from the counts its run recorded.
 *
 * A SEASON'S SEARCH MAY SPLIT IT INTO ITS EPISODES, and « le résultat arrivera » said nothing of how many were
 * searched, nor that none was. An account that may not read the runs is told nothing more.
 *
 * @param runUid The search's run.
 * @param title The follow's title.
 */
async function saySearched(runUid: string, title: string): Promise<void> {
  const run = await read<RunDetail>(`/api/v1/pipeline/history/${encodeURIComponent(runUid)}`).catch(() => null);
  const counts = run?.steps?.find((step) => step.counts?.waiting !== undefined)?.counts;
  if (counts == null) return;
  const { available = 0, waiting = 0, unverified = 0 } = counts;
  const named = { title: baseTitle(title) };
  const said = [
    available + waiting > 0 ? i18next.t("verbs.acquisition.searchDone", { ...named, count: available + waiting, found: available }) : null,
    unverified > 0 ? i18next.t("verbs.acquisition.searchDoneUnread", { ...named, count: unverified }) : null,
  ].filter((one) => one !== null);
  toast?.show({ message: said.length > 0 ? said.join(" ") : i18next.t("verbs.acquisition.searchNone", named) });
}

/**
 * Reads a search's results again once its run has settled, and draws them on the open sheet.
 *
 * THE SHEET IS PRODUCED ONCE FROM THE CACHE and subscribes to nothing, so it is redrawn after the reads
 * have landed. « all », because a sheet may stand over a page that reads no follows: a read nothing
 * observes is otherwise only marked stale, and the redraw would find the old answer.
 *
 * @param runUid The run the search was answered with.
 */
async function readResultsOnceSettled(runUid: string): Promise<void> {
  await runSettled(runUid);
  await Promise.all(SEARCH_RESULTS_READ_FROM.map(
    (queryKey) => sharedQueryClient?.invalidateQueries({ queryKey, refetchType: "all" })));
  panel.redraw();
}
// An incomplete series: what is done about its missing episodes is said where it
// will be seen moving, on « Maintenant ». A LINK from the panel, followed as
// one (§ 16, Q12): it stacks on the panel, whose entry is kept, so Retour gives
// the page and the panel back.
// A FOLLOWED SERIES IS SEARCHED FOR (row 836, L1): the act carries the follow's key and sends what « Chercher
// maintenant » sends, saying what the server answered. A series NOBODY follows is never offered this act: its panel
// leads with « Suivre », which is what searches (`primaryAction`).
registerVerb("complete", (title, element) => {
  followLink?.("acq", "now");
  const key = idOn(element, "followKey");
  if (key !== null) return searchNow(title, key);
  // FOLLOWED, BUT ITS SEARCH IS NOT THIS ACCOUNT'S (another member's follow, or no pilot right): said, nothing sent.
  toast?.show({ message: i18next.t("verbs.acquisition.completionNotOffered", { title: baseTitle(title) }) });
});
// The journey is a panel of its own, opened OVER the one it was asked from:
// that panel keeps its entry, so a Back from the journey puts it back.
// ITS SUBJECT IS THE ID THE ACT CARRIES, its card's wanted row's, else its tunnel's (`ladderIdOf`, DESIGN § 3.2).
registerVerb("journey", (ladderId) => panel.produce("ladder", ladderId));
registerVerb("more", () => panel.produce("more"));

// A search cross: an empty search shows the whole list again. The attribute names
// the tab's key; « Suivis »' own, `filter`, is what an empty one means.
registerVerb("clear-filter", (key) => {
  store.write({ [key || "filter"]: "" });
  redraw();
});

// A swipe row's « Chercher »: the row comes back to rest, and what « Chercher maintenant » asks is asked, on the
// follow's key the row carries. It only said its own label over the title, and no search was ever sent.
registerVerb("search-again", (title, element) => {
  settleSwipeRow(element);
  const key = idOn(element, "followKey");
  if (key === null) return void toast?.show({ message: i18next.t("verbs.acquisition.refused") });
  return searchNow(title, key);
});

/* ARRIVING AT THIS PAGE OPENS THE TAB OPENED LAST on this device, « Suivis » the
   first time — whoever asked for it: the tab is a setting of the page, and a
   landing from somewhere else is not the same as looking at the page one is
   already on. Beneath the candidates screen it is « À traiter », the list that
   screen answers (`landingTab`). The engine's own landing branch wrote
   this dial itself; the frame that answers the tap now cannot, since the dial is
   this page's name and not the frame's (invariant 10), so it asks through the
   landing door and the write is made here. A control that NAMES the tab it
   lands on is obeyed: a link to what waits for the hand opens « À traiter ». */
fillLandingDoor((page, dial) => {
  if (page !== "acq") return;
  // A LANDING MAY NAME ONE CARD after its tab (`now:Silo|S03`): that card is
  // brought into view, focused and highlighted (`./landing`).
  const { tab, acquisition } = dialParts(dial);
  const landed = landingTab(tab);
  store.write({ acqTab: landed });
  // LOOKED FOR WHILE HE STAYS on that tab of this page, and no longer (row 781).
  if (acquisition !== undefined) landOnCard(acquisition, () => staysOn(store.read().state, landed));
});

/* DÉCOUVRIR'S HEADER, cut at the view switch, says its sentence whole in a panel. */
registerVerb("discover-header", () => panel.produce("discover-header"));
