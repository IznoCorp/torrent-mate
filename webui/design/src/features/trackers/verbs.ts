// THE « TRACKERS » PAGE'S VERBS, declared to the tap registry.
//
// THE DECLARATION RUNS AT MODULE EVALUATION, named once in
// `app/panel-contributions.ts`, like its neighbours.
import { registerVerb } from "../../lib/verbs";
import { fillLandingDoor, panel, recordAddress, redraw, replaceAddress } from "../../lib/shell-doors";
import { HELD, quietWhenCancelled, read, send, sharedQueryClient } from "../../lib/query-client";
import { store } from "../../lib/store-access";
import { heldCatalogue, type Tracker } from "./queries";
import { pendingEdits } from "../../lib/pending-edits-door";
import { activationOf, activationSetting, switchEdit } from "./activation";
import { onEditsWritten } from "../../lib/pending-edits-door";
import { tabMemory } from "../../lib/tab-memory";
import { sayWriteFailure, sayWriteHeld } from "../../lib/say-write-failure";
import { closeThenApply } from "../../ui/pill-select";
import i18next from "i18next";
import { whileTaken } from "../../lib/act-taken";
// « Retirer de qBittorrent » declares its own verb, and a torrent's panel its producer.
import "./remove-verb";
import "./panel-torrent";
import "./panel-selector";
import "./panel-tracker";
import "./cross-seed-verbs";
import "./ratio-verbs";
import { RATIO_KEEPER_KEY, TRACKERS_KEY } from "../../lib/query-keys";

// « TORRENTS » THE FIRST TIME, THEN THE TAB OPENED LAST on this device — the
// rule every tabbed page follows, through the memory they share.
const TABS = new Set(["torrents", "trackers", "rwk"]);
const MEMORY = tabMemory("trackers-tab", "torrents", TABS);
// Between a landing dial's tab and the tracker it names.
const DIAL_SEPARATOR = ":";

/* A TAB IS A SETTING OF THE PAGE, never an arrival: its address REPLACES the
   entry it is on, so a back leaves the page rather than stepping between tabs,
   and the list starts again from the top. */
registerVerb("trackers-tab", (tab) => {
  MEMORY.remember(tab);
  store.write({ trackersTab: tab });
  const port = document.getElementById("port");
  if (port !== null) port.scrollTop = 0;
  redraw();
  replaceAddress?.();
});

/* ARRIVING AT THIS PAGE OPENS THE TAB OPENED LAST, « Torrents » the first time —
   whoever asked for it. A control that NAMES the tab it lands on is obeyed, and
   one naming a tracker after it (`trackers:c411`, a deferred card's path) lands
   with that tracker's entry open. */
fillLandingDoor((page, dial) => {
  if (page !== "trackers") return;
  const [tab, tracker] = (dial ?? "").split(DIAL_SEPARATOR);
  store.write({ trackersTab: TABS.has(tab) ? tab : MEMORY.remembered() });
  // A LANDING THAT NAMES NO TRACKER LANDS UNFILTERED: a filter left from before
  // is not carried into an arrival that did not ask for it.
  store.write({ trackersFilter: tracker || "", trackersObligation: "" });
  // A LANDING THAT NAMES A TRACKER ON « Trackers » OPENS ITS PANEL, once the
  // roster has answered — the row it names, open for the one who asked.
  if (tab === "trackers" && tracker) void openTrackerWhenRead(tracker);
});

/**
 * Opens one tracker's panel once the roster holds it — and none when the
 * cache's reset cancels the read.
 *
 * @param tracker The tracker's configured name.
 */
async function openTrackerWhenRead(tracker: string): Promise<void> {
  try {
    await sharedQueryClient?.ensureQueryData({ queryKey: TRACKERS_KEY, queryFn: async () => read<Tracker[]>(TRACKERS_KEY[0]) });
  } catch (failure) {
    quietWhenCancelled(failure);
    return;
  }
  panel.produce("tracker", tracker);
}

/* A ROW'S BODY opens its tracker's panel. */
registerVerb("tracker-open", (tracker) => panel.produce("tracker", tracker));

/* THE ROW'S SWITCH files the pending edit Réglages files for the same setting:
   nothing is written until the save bar is used, and the switch draws the
   pending value meanwhile. */
registerVerb("tracker-switch", (tracker) => {
  const door = pendingEdits();
  if (door === undefined) return;
  // THE SETTING AS THE CATALOGUE SERVES IT: none while it is unread, or where no save writes it —
  // the row then draws no switch, and a tap that still reached here files nothing.
  const identity = activationSetting(tracker, heldCatalogue());
  if (identity === null) return;
  const served = sharedQueryClient?.getQueryData<Tracker[]>(TRACKERS_KEY)?.find((one) => one.name === tracker);
  const edit = switchEdit(served, door.pending(identity), activationOf(tracker, heldCatalogue()));
  door.file(identity, edit.value, edit.kept);
});

/* A SETTING SAVED, from Réglages or from this page: the trackers' summary carries
   each tracker's alert threshold, so it is asked again — the chip and the bar's
   badge move in the render that follows, never at the next ratio measured. */
onEditsWritten(() => Promise.all([TRACKERS_KEY, RATIO_KEEPER_KEY]
  .map((queryKey) => sharedQueryClient?.invalidateQueries({ queryKey }))));

/**
 * Lands on the « Torrents » tab filtered to one tracker, or to none: both dials
 * of the page set at once, an adjustment like a tab.
 *
 * @param tracker The tracker, or "" for every one.
 */
function filterTo(tracker: string): void {
  MEMORY.remember("torrents");
  store.write({ trackersTab: "torrents", trackersFilter: tracker });
  const port = document.getElementById("port");
  if (port !== null) port.scrollTop = 0;
  redraw();
  replaceAddress?.();
}

/* « VOIR LES TORRENTS », in a tracker's panel: an ARRIVAL from the layer, never
   the selector's adjustment (D-L13-1). The panel closes KEEPING its entry, the
   « Torrents » tab filtered to the tracker stacks over it, and Retour reopens
   the panel on « Trackers » — as the torrent panel's « Voir la fiche » does. */
registerVerb("trackers-see", (tracker) => {
  panel.close(true);
  MEMORY.remember("torrents");
  store.write({ trackersTab: "torrents", trackersFilter: tracker, trackersObligation: "" });
  const port = document.getElementById("port");
  if (port !== null) port.scrollTop = 0;
  redraw();
  recordAddress?.();
});

/* THE SELECTOR'S PILL raises its choices. */
registerVerb("trackers-selector", () => panel.produce("trackers-selector"));

/* A CHOICE closes the panel, then filters — ONCE THE PANEL'S ENTRY HAS LEFT, so
   the filter's address replaces the page's own entry, never the panel's, and
   nothing is pushed. */
registerVerb("trackers-choose", (tracker) => closeThenApply(() => filterTo(tracker)));

/* THE OBLIGATION'S PILL raises its choices, and a choice filters as the tracker's does. */
registerVerb("obligation-selector", () => panel.produce("obligation-selector"));
registerVerb("obligation-choose", (obligation) => closeThenApply(() => {
  store.write({ trackersObligation: obligation });
  const port = document.getElementById("port");
  if (port !== null) port.scrollTop = 0;
  redraw();
  replaceAddress?.();
}));

/* « VU » ON A BROKEN OBLIGATION, in its tracker's panel: the write marks it
   seen, then the summary is asked again — the row stays, saying it was seen, and
   leaves the alert's count in the render that follows. Seen is not gone.
   A REFUSAL IS SAID (row 666): the row stayed unseen with no word. */
registerVerb("obligation-seen", (value, element) => {
  const [tracker, infoHash] = value.split(":");
  if (!tracker || !infoHash) return;
  // TAKEN AT THE TAP: « Vu » turns busy and is said in progress; a second tap writes nothing more.
  return whileTaken(`obligation-seen:${value}`, i18next.t("verbs.trackers.remove.seenGoing"), element, () => send(
    "POST",
    `/api/v1/trackers/${encodeURIComponent(tracker)}/broken-obligations/${encodeURIComponent(infoHash)}/seen`,
  ).then(async (answer) => {
    // KEPT BY THE OUTBOX (row 850): the obligation is not seen yet, and the row stays as it is.
    if (answer === HELD) return sayWriteHeld();
    await sharedQueryClient?.invalidateQueries({ queryKey: TRACKERS_KEY });
    // THE PANEL IT WAS TAPPED IN is drawn again from the answer: the row says « vue ».
    panel.redraw();
  }).catch(sayWriteFailure));
});
