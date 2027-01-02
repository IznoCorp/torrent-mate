// The bottom panel's verbs, and the address an addressed panel travels at.
//
// The store arrives as an ARGUMENT rather than being read off `window`: this
// module is what a producer's `open` runs through, so the thing it writes is
// the thing the boot handed it, and no reader has to work out which of the two
// doors was meant.
import { installArtworkArrival } from "./artwork-arrival";
import { flushSync } from "react-dom";
import i18next from "i18next";
import {
  holderFor,
  namedBy,
  needsFor,
  producerFor,
  producerNeeds,
  refuseProducer,
  registeredProducers,
  type PanelDescriptor,
  type PanelNeed,
} from "../ui/panel/contract";
import { accountQuery, heldRights } from "../lib/account";
import { mayRead } from "../lib/rights";
import { hashKey, type QueryClient } from "@tanstack/react-query";
import type { Store } from "./store";
import { fillPanelDoor, bridge, toast } from "../lib/shell-doors";
import { panelRecord } from "../lib/navigation-entry";
import { panelLeft, panelOpened } from "../lib/panel-opening";
import { installDockedDetail } from "./docked-detail";
import { askNeeds } from "./ask-needs";
import { registerLayer, unwindLayer } from "./layers";
import { followStaleReads, readsOfPanel, standAgain } from "./panel-stale-read";
import { askPanel, interfaceMoved, lastAsk, stillAsked, watchLandings } from "./panel-moves";
import { isOnItsOwnEntry, notOpenedWords, panelAddress, subjectGoneWords } from "./panel-readers";

/** Re-asks for what the moved producers read — filled at install. */
export let refillProducers: (() => void) | undefined;

/** Whether the open panel draws a read, by its hash: nothing observes what a producer reads. Filled at install. */
export let isReadByOpenPanel: (hash: string) => boolean = () => false;


/* The bottom panel, as the shell's verbs — what every legacy producer calls
   instead of the dead `openSheet(html)`. The descriptor of FACTS crosses
   untouched; the markup is `PanelContent`'s business.

   The store write is flushed SYNCHRONOUSLY, and that is the whole subtlety of
   moving this layer. React commits a frame later by default, while the legacy
   layer's callers were written against a DOM that was already updated when
   `openSheet`/`closeSheet` returned: `data-del` closes the sheet and opens a
   dialog on the next line, and the dialog raises the SAME shared `#scrim` — a
   commit landing after that line would clear the scrim out from under the
   dialog. Flushing keeps the ordering every caller already relies on, and the
   panel's own content changes in the same task as the class that reveals it,
   so the sheet never slides in showing the previous panel for a frame. */
/* Raised while a panel is being put back onto the entry that ALREADY records
   it. It is the one case where a panel opens and history must not move: a
   Forward lands on the layer entry the first open pushed, and that entry is
   already there, already `{ layer: "sheet" }`, already carrying the panel's own
   address. Pushing a second one would leave a duplicate the next Back spends
   without taking the panel's address off. */
let onCurrentEntry = false;

/* WHAT IS ON SCREEN, so it can be produced again from a cache that has moved.
   A producer reads the cache once, at open; nothing subscribes to that key
   while the panel is up. So a verb pressed INSIDE a panel — which refetches
   what the panel reads — moved the layer and left the surface it was pressed
   on saying what it said before the act. The surface BEHIND the panel updated,
   because that one is observed, which is exactly what made the defect read as
   « nothing happened » from the only place the operator was looking.

   Kind and subject and not a descriptor: a descriptor is the answer from the
   cache as it WAS, and putting that back would redraw the same stale sheet. */
let openKind: string | null = null;
let openSubject = "";
/* What the open panel named that the account's rights let it see, when it was drawn (`namedBy`). */
let openNamed: string | null = null;

/* WHAT THE PANEL ON SCREEN IS ABOUT, null while none is: the same subject drawn again is the same opening, whose
   fields keep what is typed; another one, or the same after a close, is a new one (`lib/panel-opening.ts`). */
let shownSubject: string | null = null;

/**
 * Runs a producer's open with the history write suppressed.
 *
 * The producer is called through this door rather than handed an argument,
 * because the argument would have to travel through every producer that opens
 * a panel — and they open it by describing FACTS, which is the whole of what
 * they are meant to know.
 *
 * Args:
 *     open: The producer call that opens the panel.
 */
function openPanelOnCurrentEntry(open: () => void): void {
  onCurrentEntry = true;
  try {
    open();
  } finally {
    onCurrentEntry = false;
  }
}

/**
 * Installs the panel's verbs into the panel door.
 *
 * Called from the boot once the store exists and after the history bridge is
 * in place — `openPanel` below pushes a layer entry through it.
 *
 * Args:
 *     store: The single owner of the mutable state.
 *     queryClient: The cache a producer reads. It arrives as an ARGUMENT for
 *         the reason the store does — the thing a producer reads is the thing
 *         the boot handed this module, and no reader has to work out which of
 *         two doors was meant.
 */
export function installPanelHost(store: Store, queryClient: QueryClient): void {
  // INSTALLED FROM HERE FOR THE REASON THE CARRIED POSTER WAS: `app/shell.tsx`
  // stands at 398 of a 400-line hard ceiling and an import plus a call would put
  // it AT it. This is the nearest installer that boots once and owns no surface.
  installArtworkArrival();
  watchLandings(store);
  // BESIDE ITS LIST, a row's detail is drawn by the same producers and is no layer (`docked-detail.ts`).
  const beside = installDockedDetail(store, queryClient);
function openPanel(
  descriptor: PanelDescriptor,
  produced?: { kind: string; subject: string },
): void {
  // Same order as the legacy `openSheet`: the layer first, the history entry
  // second. This file is SHELL code — the seam itself — so it writes the store
  // directly rather than through data.ts's `writeUiState` component door.
  // THE PANEL OPENS BY ITS OWN SLIDE, and the view transition that briefly
  // wrapped this is GONE (operator, 2026-08-31). It existed to carry the
  // poster from the tile into the panel; the operator watched the real
  // slow-motion and withdrew the gesture — « la transition poster entre liste
  // et panneau n'est vraiment pas fluide du tout, elle est même très
  // dérangeante ». What replaced it is drawn and named: the panel keeps the
  // slide its own stylesheet gives it on the way IN, and on the way OUT — when
  // « Voir la fiche » leaves it for the media screen — it is captured leaving
  // by the navigation's own transition, under the name `leaving-panel`. Nothing
  // is wrapped HERE, and that is still the decision.
  //
  // Wrapping the opening WITHOUT the carry would have been worse than nothing:
  // the sheet already slides up in its own stylesheet, and a view transition
  // over it is the same two-systems-one-element defect the hero paid for.
  const subject = produced ? `${produced.kind}:${produced.subject}` : descriptor.address ?? descriptor.title;
  const wasOpen = isPanelOpen();
  if (!wasOpen || subject !== shownSubject) {
    if (wasOpen) panelLeft();
    panelOpened();
    shownSubject = subject;
  }
  flushSync(() =>
    store.write({ panelDescriptor: descriptor, panelOpen: true }),
  );
  if (onCurrentEntry || isOnItsOwnEntry(produced)) return;
  try {
    // D1's second tier: a panel whose subject is stable travels in the query,
    // so a reload reopens it. One with no `address` is transient and keeps the
    // address it opened over.
    bridge.pushLayer(
      "sheet",
      descriptor.address ? panelAddress(descriptor.address) : undefined,
      produced ? panelRecord(produced.kind, produced.subject) : undefined,
    );
  } catch (error) {
    // B-026's own residual: `window.__bridge` is assigned synchronously at this
    // module's top level, before any producer can call `open` — so unlike
    // the legacy `openSheet` swallow this copies, there is no boot-time
    // window where the bridge is genuinely absent. A throw here means the
    // write itself failed, and the store above already flushed the panel
    // open: silence would leave the interface showing the panel with no
    // history entry recording it, the exact URL/UI disagreement DOIT-10
    // forbids. Same wiring as `recordPath`'s and `data-navgo`'s own
    // tails.
    // ENGLISH, and not in `fr.json`: a console message is a tool message,
    // read by a developer, never by a reader of the interface.
    console.error("openPanel: navigation write failed", error);
  }
}

function closePanel(pop?: boolean): void {
  // A CLOSE IS A MOVE, asked for or not: every landing verb closes the sheet,
  // and a panel still waiting for its read must not rise after it (R513).
  interfaceMoved();
  // Guarded per LAYER, exactly as `closeSheet` was: closing an already-closed
  // sheet would consume a history entry that belongs to someone else.
  // BESIDE ITS LIST nothing closes: what the act moved is read again.
  if (!isPanelOpen()) {
    beside.redraw();
    return;
  }
  openKind = null;
  openSubject = "";
  shownSubject = null;
  panelLeft();
  flushSync(() => store.write({ panelOpen: false }));
  // `pop` means the entry is already being popped by the gesture that got us
  // here; otherwise the layer unwinds its own, through the ladder's latch.
  if (!pop) unwindLayer("sheet");
  beside.redraw();
}

// The STORE answers, never the DOM: a legacy caller asks in the middle of its
// own task ("is a layer up before I open a screen?"), and the store is right
// at that instant whatever React has painted.
function isPanelOpen(): boolean {
  return store.read().state.panelOpen === true;
}

/* OPENS A PANEL BY KIND — the seam every moved producer arrives through, and
   the reason `app/` learns no domain in the process: `kind` and `subject` are
   opaque strings here. The dying engine's delegation asks for « the panel about
   this », and which feature answers is the registry's business.

   A producer that answers `null` opens nothing. That is not a failure to
   report: it is the honest reply for a subject the cache does not hold yet, and
   it is what the engine's own producers already did by returning early. A KIND
   nobody registered is the other case entirely, and it RAISES — the two look
   the same from outside and only one of them is a defect. */
/* SET FOR THE ONE SYNCHRONOUS CALL `redrawPanel` makes, and captured by the deferred open it may start: a redraw
   whose subject left closes the panel (`subjectGoneWords`), where a tap or a typed address is told it opens nothing
   (`notOpenedWords`). */
let redrawing = false;

/* HOW MANY RIGHTS MOVED are still being read again. A panel whose subject leaves meanwhile left with the right: read
   by the event's other path first, where the account answered after the queue, it was said « no longer in progress ». */
let withdrawals = 0;

function producePanel(kind: string, subject = ""): Promise<void> | undefined {
  const produce = producerFor(kind);
  if (produce === null) refuseProducer(kind);
  const asked = redrawing ? lastAsk() : askPanel();
  const descriptor = produce(subject, { held });
  if (descriptor !== null) {
    openKind = kind;
    openSubject = subject;
    openNamed = namedBy(kind, subject, { held });
    openPanel(descriptor, { kind, subject });
    readStaleNeeds(kind, subject);
    return undefined;
  }
  /* NOTHING IN THE CACHE YET — so it is asked for, and the panel opens when the
     answer lands. This is not a retry loop dressed up: it is the one case a
     producer reading a cache has that a producer reading a FIXTURE never had,
     and it was measured rather than foreseen. A panel asked for on a cold cache
     — an address typed, a tap before the read — is produced in the SAME tick. The engine's producer had its
     fixture in hand and always opened; this one would have opened nothing.

     WHAT IT DOES NOT DO is draw anything new. Same descriptor, same rendering,
     one beat later on a cold cache and not at all different on a warm one. A subject the layer
     genuinely does not have still opens nothing, which is where this stops. */
  /* AND THE SUPPRESSION TRAVELS WITH THE DEFERRED OPEN, which is the whole of
     the paragraph above read once more. `openPanelOnCurrentEntry` clears its
     flag in a `finally` around a SYNCHRONOUS call: an open that lands a beat
     later happens after that window has shut, so the addressed reopen pushed
     exactly the duplicate entry the flag exists to prevent — measured, not
     reasoned: inside the window `history.length` read 3 with the panel closed,
     and 4 with it open once the promise settled, where a warm producer read
     4 → 4 → 4.

     It is GUARANTEED rather than occasional for any kind whose `needs` is a
     function of the subject: those are excluded from the boot's prefill by
     construction, so the first ask for any subject is always cold. The flag is
     captured here and put back around the open, which is the only place that
     knows both that the open was deferred and that it was addressed. */
  const addressed = onCurrentEntry;
  const silent = redrawing;
  /* AND IT IS HANDED BACK: the verb tapped holds its control until the panel opens (`lib/verbs.ts`), so the tap is
     seen taken while its read is out. */
  return askNeeds(queryClient, needsFor(kind, subject)).then(() => {
    /* THE INTERFACE MOVED WHILE THE READ WAS OUT — a landing, a close, a newer
       ask — so what was asked for is no longer what is shown (`panel-moves.ts`). */
    if (!stillAsked(asked)) return;
    // THE PANEL IT WAS TO PUT BACK HAS GIVEN ITS PLACE to the one a tap asked for: it is not laid over it.
    if (silent && (openKind !== kind || openSubject !== subject)) return;
    const landed = produce(subject, { held });
    if (landed === null) {
      /* THE ANSWER CAME AND THE SUBJECT IS NOT IN IT. Before `panelHolds`
         learned to say « not yet », the engine's addressed table refused this
         case itself and said so in the console; now it reaches here instead,
         and a silent nothing would be a worse diagnosis than the refusal it
         replaces.

         ENGLISH, and not in the i18n resources: a console message is a tool
         message, read by a developer, never by a reader of the interface. */
      if (silent) {
        /* THE OPEN PANEL'S SUBJECT IS GONE: left as it was, it said for ever the state its subject had left. A read
           that failed proves nothing of it, and the panel then stays. */
        const unread = needsFor(kind, subject)
          .some((required) => queryClient.getQueryState(required.queryKey)?.status === "error");
        if (unread) return;
        closePanel();
        // THE ACT THAT ENDED IT SAYS ITS OWN, where one did.
        if (toast?.read?.()?.shown !== true) toast?.show({
          message: withdrawals > 0 ? i18next.t("navigation.panelWithdrawn") : subjectGoneWords(queryClient, kind, subject),
        });
        return;
      }
      console.warn(
        "the panel's subject is not in what the layer answered, and nothing opens:",
        kind, subject);
      /* AND THE READER IS TOLD, on the screen (served-state P2, the auditor's round 2 on torrent-mate#1416):
         an id address typed or reloaded cold, or a tap whose id is gone, opened nothing in silence. */
      toast?.show({ message: notOpenedWords(queryClient, kind, subject) });
      return;
    }
    /* RECORDED HERE AS WELL AS ON THE SYNCHRONOUS PATH, and leaving it out
       made `redraw` silently do nothing on the path it matters most. This
       branch is not the rare one: any kind whose `needs` depends on its subject is excluded from the boot's prefill
       by construction — the paragraph above says so — so THE FIRST ASK FOR ANY
       SUBJECT IS ALWAYS COLD and always arrives here. Measured: producing the
       same panel by hand redrew it, and `redraw` did not, because the panel on
       screen had been opened down this branch and nothing knew what it was. */
    openKind = kind;
    openSubject = subject;
    openNamed = namedBy(kind, subject, { held });
    if (addressed) openPanelOnCurrentEntry(() => openPanel(landed, { kind, subject }));
    else openPanel(landed, { kind, subject });
    // ITS NEEDS WERE JUST READ, what it draws beyond them was not: an event that had marked it left a season's figures
    // of before the search on the panel for as long as it stayed open.
    readStaleNeeds(kind, subject);
  });
}

/* A READ AN EVENT MADE STALE is asked again, and the open panel put back on it (`panel-stale-read.ts`). */
const onScreen = {
  open: () => (openKind === null || !isPanelOpen() ? null : {
    kind: openKind, subject: openSubject, named: openNamed, drawn: store.read().state.panelDescriptor,
  }),
  redraw: redrawPanel,
};
const readStaleNeeds = followStaleReads(queryClient, onScreen);
isReadByOpenPanel = (hash) => {
  const open = onScreen.open();
  return open !== null && readsOfPanel(queryClient, open.kind, open.subject).some((need) => hashKey(need.queryKey) === hash);
};

/* WHAT A PRODUCER SEES OF THE CACHE, and all it sees. `getQueryData` answers
   what has landed and `undefined` where nothing has — synchronously, which is
   the whole requirement: a producer is called from a click handler that cannot
   await. */
function held<Result>(key: readonly unknown[]): Result | undefined {
  return queryClient.getQueryData<Result>(key);
}

/* WHAT THE PRODUCERS NEED, ASKED FOR: a query with an OBSERVER is asked by that
   observer, and a producer has none — it is called from a click, not rendered.
   This is the boot's asking.

   FILLED HERE AND FIRST CALLED BY THE SHELL, which is an ordering and was
   measured: this module is installed BEFORE `installMockNetwork()`, so a fetch
   started on this line leaves before there is a layer to answer it, and the
   cache stays empty in a way that reads exactly like a producer with nothing to
   say. The shell's first call runs after the mocks — the same position
   `installSuggestionsLookup` fills its own reserve from. */
refillProducers = () => {
  for (const required of producerNeeds()) {
    if (required.right === undefined) void queryClient.prefetchQuery(required);
    // WHO IS ASKING IS READ FIRST: before the account has landed, nothing says it may (a member was refused 403 on
    // every page it opened). Nobody signed in: nothing is asked.
    else void queryClient.ensureQueryData(accountQuery).then(
      () => (mayRead(required, heldRights) ? queryClient.prefetchQuery(required) : undefined), () => undefined);
  }
};

/* DOES A FEATURE HOLD THIS SUBJECT — asked by the engine's addressed-panel
   table before it opens anything from a typed address. A kind that declares no
   answer answers FALSE rather than true: an address anyone can type is refused
   when nobody has said it is holdable, which is the table's own three-ways-to-
   refuse discipline and not a new one.

   AND A « NO » THE CACHE CANNOT YET MEAN IS NOT A NO. A holder reads the query
   cache, and before this wave the same question was answered from a FIXTURE the
   engine had in hand — so cold and warm could not differ. They can now, and the
   difference was measured rather than reasoned: on a build of `4c0e274a7` a
   Forward onto an evicted `setting:` entry reopens the panel (`open: true`,
   `history.length 5 → 5`, no warning); on this seam without the clause below it
   is refused with « the addressed panel names nothing this interface holds »,
   and the address stays in the bar naming a panel that never comes back —
   which is the URL and the interface disagreeing, DOIT-10's own subject.

   So a holder's `false` is taken at face value only when the cache could
   actually have told it. When one of the kind's own needs has not landed, the
   honest answer is « not yet », and « not yet » resolves: `producePanel` below
   asks for what the kind needs and opens when the answer lands, or opens
   nothing and says so. The decision moves to the one place that can wait for
   it, which is exactly what the deferred open does one layer along.

   WHAT IT COSTS, deliberately: while a need is unlanded this answers TRUE for
   ANY subject, so a typed address naming nothing real is refused a beat later
   by `producePanel` — after one asking of the layer — instead of at once. That
   is the price of not refusing the addresses that ARE served, and the refusal
   still says so on the console. */
function panelHolds(kind: string, subject: string): boolean {
  const holds = holderFor(kind);
  if (holds === null) return false;
  if (holds(subject, { held })) return true;
  return needsFor(kind, subject).some(
    (required) => held(required.queryKey) === undefined,
  );
}

/* PUTS THE OPEN PANEL BACK, produced from the cache as it is NOW.
   `openOnCurrentEntry` because the entry this panel pushed is the one being
   stood on: producing again without it would push a duplicate the next Back
   spends without taking the panel's address off. It is silent when nothing is
   open, so a verb may call it unconditionally — the verb cannot know whether
   it was pressed inside a panel or on a screen, and making it ask would put
   that question in every caller. */
function redrawPanel(): void {
  beside.redraw();
  if (openKind === null || !isPanelOpen()) return;
  const kind = openKind;
  const subject = openSubject;
  redrawing = true;
  try {
    openPanelOnCurrentEntry(() => void producePanel(kind, subject));
  } finally {
    redrawing = false;
  }
}

fillPanelDoor({
  open: openPanel,
  close: closePanel,
  isOpen: isPanelOpen,
  openOnCurrentEntry: openPanelOnCurrentEntry,
  produce: producePanel,
  redraw: redrawPanel,
  standAgain: () => {
    beside.standAgain();
    withdrawals += 1;
    void standAgain(queryClient, onScreen, () => {
      closePanel();
      toast?.show({ message: i18next.t("navigation.panelWithdrawn") });
    }).finally(() => {
      withdrawals -= 1;
    });
  },
  holds: panelHolds,
  /* WHICH KINDS HAVE A PRODUCER, for the rule that reads the seam from
     outside. It is a reading rather than an assertion: the rule compares it
     with what it expects to be moved, so a registration lost in a refactor is
     a fallen rule instead of a panel that silently stops opening. */
  producers: registeredProducers,
});

// ON THE LADDER, as a rung: Back asks this registration whether the sheet is
// up and closes it through the same verb the door does.
registerLayer("sheet", { isOpen: isPanelOpen, close: closePanel });
}
