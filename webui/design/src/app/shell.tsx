// The strangler shell. One owner for the URL and the history: this router.
// The legacy engine (`engine/legacy.js@c0a5062ac`) kept its navigation LOGIC
// (what to push, when to unwind) and lost only its primitives; what navigates
// now speaks to the bridge door, implemented on the router's history.
//
// Every name reached from the legacy fragment — the window seams, their
// member names, the route paths and the `data-*` vocabulary — is the seam
// itself and stays as the fragment spells it; only what lives entirely
// inside this file is named freely.
//
// The base layer, FIRST of all, and it is a cascade decision rather than a
// stylistic one. Vite emits an imported stylesheet as a <link> in <head>,
// while the prototype fragment carries its own <style> in <body>: head before
// body is base before components, which is the order D3 asks for. A CSS import
// placed after another would reorder the emitted sheet, and the reset would
// then win against a component that had every right to override it.
// The tokens come before the base layer, and both before anything else: the
// base layer spends the scale, so the sheet that DECLARES it has to be earlier
// in the emitted stylesheet.
import "../styles/theme.css";
import "../styles/base.css";
// The i18n bootstrap is the first import that RUNS, for its side effect
// (initialising `i18next`) — every migrated screen calls `useTranslation()`,
// and the first of them can render before any other import here settles. The
// stylesheet above it is emitted, not executed, so it takes no turn.
import "../i18n";
import { RouterProvider } from "@tanstack/react-router";
import React from "react";
import ReactDOM from "react-dom/client";
// What the features contribute to the panel — blocks and producers, each
// registered by its module's own evaluation. The LIST is `panel-contributions`,
// which is a file rather than four lines here because it gains an entry per
// feature converted and this file may only lose lines.
import "./panel-contributions";
// And the FRAME's own verbs — the page a control names, the two landings, the
// drawer, a message, the surface phase and the addressed panel. They are named
// here rather than in the list above, which is what the FEATURES contribute:
// these are the shell answering for itself, and they register at evaluation.
import "./frame-verbs";
import { createStore } from "./store";
import { installFocusManager } from "./focus";
import { installFocusClear } from "./focus-clear";
import { installKeys } from "./keys";
import { installFocusSpacer } from "./focus-spacer";
import { installMockNetwork } from "../mocks";
import { scenario } from "../mocks/scenario";
import { bootClock } from "../lib/clock";
import { installSignedInAvatar } from "../features/account/avatar";
import { installPushRefresh } from "../features/account/push-device";
import { router } from "./router-tree";
import {
  history,
  installHistoryBridge,
  installScreenBridge,
} from "./history-bridge";
import { installScrollRestoration } from "./scroll-restoration";
import { installPanelHost, isReadByOpenPanel, refillProducers } from "./panel-host";
import { askPicturesAgain } from "../lib/picture-rounds";
import { onReconnection } from "../lib/relay-condition";
import { installFailedReads } from "./failed-reads";
import { installLiveUpdates } from "./live-updates";
import { installRelay } from "../lib/relay";
import { installRelayRecovery } from "./relay-recovery";
import { installOutboxWiring } from "./outbox-wiring";
import { installUpdateDiscipline } from "./worker-registration";
import { installUnloadGuard } from "./unload-guard";
import { ConnectionMark, ConnectionNotice } from "./connection-notice";
import { Frame } from "./frame";
import { installArrival } from "./arrival";
import { installNotificationTap } from "./notification-tap";
import { installNavigation } from "../lib/navigate";
import { QueryClientProvider } from "@tanstack/react-query";
import {
  createQueryClient,
  installSharedQueryClient,
} from "../lib/query-client";
import { installDayTurn } from "../lib/day-turn";
import { installForegroundRefresh } from "../lib/foreground-refresh";
import { installReadRecovery } from "../lib/read-recovery";
import { followAccountLanguage } from "../lib/account";
import { installDecisionLookup } from "../features/acquisition/decision-queries";
import {
  installLibraryDelete,
} from "../features/library/queries";
import { installLandingRedraw } from "./landing-redraw";
import { installNavigationSeam } from "./navigation-seam";
import {
  installFollowActions,
  installSuggestionsLookup,
} from "../features/acquisition/queries";
import { installFeatureVerbs } from "./feature-verbs";
import { resumeAskedOutcomes } from "../features/acquisition/plex-check-watch";
import { resumeAskedPasswords } from "../features/account/password-outcome";
import { resumeAskedRescrapes } from "../features/media/rescrape-outcome";
import { resumeAskedCommands } from "../features/maintenance/command-end";
import { resumeAskedRestart } from "../features/settings/restart";
import { resumeAskedCrossSeeds } from "../features/trackers/cross-seed-end";
import { installVerbs } from "../lib/verbs";
import { keepPicturesInPlace } from "../lib/picture-drag";
import { installSwipeArbitration } from "../lib/swipe-arbitration";
import { installPullIndicator } from "./pull-indicator";
import { turnShownDeck } from "../features/acquisition/discover-others";
import { installDiscoverSwipe } from "../features/acquisition/card-gestures";
import { installHeldDeparture } from "../lib/held-actions";
import { installQueueActions } from "../lib/queue";
import { installPanelPress } from "../lib/press-arbitration";
import { drawRefusing } from "../lib/held-controls";
import { installTapGuard } from "../lib/tap-guard";
import { installHoldStill } from "../lib/hold-still";
import { installReadAhead } from "./read-ahead";
import { installRedraw } from "./redraw";
import { onMessageShown } from "./toast-host";
import { installReleasesLookup } from "../features/releases/queries";
import { installByIdLookup } from "../features/acquisition/by-id-search";
import { followHeldResults } from "../features/acquisition/held-results";
import { installSearchLookup } from "../features/acquisition/search-queries";
import { installStore } from "../lib/store-access";
import { fillIconsDoor } from "../lib/shell-doors";
import { icons } from "./icons";

// THE BOOT ORDER, AND IT IS THE WHOLE OF WHAT THIS FILE DECIDES. Each call
// below installs one seam in the one position it can be installed in. The four
// modules it calls own WHAT they install; this file owns WHEN, and that is why
// they are functions rather than module-level assignments — a side effect on
// import would put this order at the mercy of the import list's shape.
//
// The history primitives FIRST: the panel host pushes a layer entry through
// them, and `openPanel`'s own error branch rests on the bridge being real
// before any producer can call `open`. That guarantee used to read « assigned
// at this module's top level »; it is this call now, and it is still before the
// engine, before the store's first write and before the first render.
// The icon paths before any of it: every surface drawn below reads them
// through the door, and filling it listens to nothing.
fillIconsDoor(icons);
// THE LONG PRESS FIRST, before anything else registers a listener: it has
// always been the first, installed while the engine module evaluated.
installPanelPress();
installHistoryBridge();
installScrollRestoration();
// before anything can navigate: a verb that knows only a path and its
// parameters belongs with the domain-free helpers, and while it lived in this
// file a screen component importing it pointed back at the module that renders
// that very screen.
installNavigation(router, history);
// The screen openers, AFTER `installNavigation`: every one of them navigates
// through `go()`.
installScreenBridge();

// The store is created here, and the engine starts only once it — and the
// bridge above — are real. No queue, no replay: the engine's own boot writes
// (the arrival state, the guard entry, the back listener) now run straight
// onto the single writer, in the engine's own order, before the first
// render. A module that never evaluates simply never calls this, and the
// startup screen — already first in the frame — stays up: a visible,
// truthful failure instead of an app with mute verbs.
const store = createStore();
installStore(store);
installUnloadGuard(store);
// A TAP ACTS ON WHAT THE FINGER AIMED AT: refused while a layer moves, and where the control under the last tap has
// just changed. On the window, in capture, so it answers before every listener of the document whatever their order.
installTapGuard(() => store.read().state, (changed) => void store.store.subscribe(changed), onMessageShown, drawRefusing);

// THE QUERY CACHE (invariant 4): server state lives in it, the address in the
// router, only ephemeral interface state in the store. Created in the BOOT for
// the reason the store is — one owner, one instant — and handed once to the
// callers that are not components, as the store is.
//
// IT SITS HERE, ABOVE THE PANEL HOST, and that is an ORDERING rather than a
// preference: the host takes the cache a producer reads, and `installSeams`
// two calls below reads the panel door, so the host cannot go down past the
// cache and the cache has to come up past the host. Nothing between its old
// position and this one reads it; its own installers all sit where they sat.
// Both arrive as ARGUMENTS rather than as `const`s closed over from below, so
// the dependency is stated instead of resting on when a function is called.
const queryClient = createQueryClient();
installSharedQueryClient(queryClient);
// A screen put away and taken back reads everything again: the reload a phone never does.
installForegroundRefresh(queryClient, document);
// A read an outage refused is asked again by itself, until its service is back.
installReadRecovery(queryClient, { page: document, network: window, inPanel: (hash) => isReadByOpenPanel(hash) });
// A screen left open past midnight says the new day.
installDayTurn(queryClient, document);
// The interface speaks the signed-in account's language from its first read on.
followAccountLanguage(queryClient);
installPanelHost(store, queryClient);

// No address BASE is computed any more, and its disappearance is the
// subtraction this lot exists for. It answered « what does this engine
// compose its page addresses against? », a question that only had to be asked
// because the engine composed them at all. It does not: a page has a real
// path, and `lib/addresses.ts` holds which.
// THE MOCK LAYER, INSTALLED BEFORE ANYTHING FETCHES (L08).
//
// Synchronously, and before the engine starts: the seam replaces `fetch`, and a
// replacement that arrived after the first request would be a race no one
// could reproduce. This is also why the layer is not a service worker: a
// worker's registration is asynchronous.
//
// Behind a build-time constant, so the switchover removes it by editing one
// value. `__MOCKS_BUILT_IN__` is replaced at build time, so the branch below is dead
// code when it is false and the bundler drops the import with it.
if (__MOCKS_BUILT_IN__) {
  installMockNetwork();
  // The page's today is the layer's frozen instant, so the dates the layer
  // answers and the day they are compared with are one day (`lib/clock.ts`) —
  // everywhere but the design host, which reads the real clock (Q6 = B).
  bootClock(__DESIGN_HOST__, scenario().now);
}

// THE NAVIGATION TABLE, PUBLISHED BEFORE THE ENGINE STARTS. The engine's own
// first render draws the tab bar from it; a seam installed afterwards would
// leave the interface opening with an empty bar until something moved.
// EVERY SCROLLING VIEW KEEPS THE ROW READ WHERE IT IS, whatever draws it.
installHoldStill();
installNavigationSeam();
installRedraw();

installArrival(store);

// `#shell` starts, in the markup, as a static sibling of `.stage`. A screen's
// `.screen{position:absolute;inset:0}` resolves against its nearest POSITIONED
// ancestor, `.device` (`position:relative`), which at that sibling position it
// does not have.
//
// Moved here, once, before the first render: into `.device`, after every
// element the markup puts there — the place it has always held among them.
// `.device` becomes the mount node's positioned ancestor, so a React
// `.screen.open` resolves its `inset: 0` against it at every viewport width,
// and the markup's own elements keep preceding it in document order, which is
// the paint order.
// A missing `#device` (a document without the fragment injected) leaves the
// node where the markup put it rather than throwing — the same fail-soft
// posture as the rest of this boot sequence.
const mountNode = document.getElementById("shell")!;
const device = document.getElementById("device");
if (device) device.appendChild(mountNode);

// Focus follows the layers, and it is installed before the first render so the
// very first drawer an operator opens is already covered. It asks nothing of
// the engine: it watches the `data-open` attribute both worlds already emit.
installFocusManager();
installFocusClear();
// The declared keys (DECIDED 6): `/` to the page's search, ↑/↓ through its rows.
installKeys();
// The caret in its field on the installed iPhone app: a focused field's scroller
// always has a pixel to scroll (B-674).
installFocusSpacer();

// E-002 IS NOT INSTALLED HERE ANY MORE. It attached to the `#drawer` the
// engine owned, which was static markup and existed at boot; the drawer is a
// component now and its node does not exist until React commits, so the
// gesture attaches from that component's own layout effect. It is unchanged
// otherwise — still the frame's gesture, still closing through
// `closeLayers` so a swipe and a scrim tap share one path.

// THE BOTTOM BAR'S HEIGHT IS NOT PUBLISHED FROM HERE ANY MORE. It was, and it
// had to be: the bar was static markup the engine filled, so the boot was the
// first moment a real height existed. The bar is a component now
// (`app/tab-bar.tsx`) and does not exist at all until React commits, so this
// call would have measured nothing and attached its `ResizeObserver` to
// nothing. It runs in that component's own layout effect instead. R84's
// « exactly one publisher » is untouched — `app/bar-height.ts` is still it.

// The dying engine asks one question synchronously that the cache now owns
// (§13: one derivation per question). It is installed here, beside the other
// seams, and it goes with the engine at L13.
installDecisionLookup(queryClient);
installLibraryDelete(queryClient);
installQueueActions(queryClient);
installHeldDeparture(document, window);
installSuggestionsLookup(queryClient);
installFollowActions(queryClient);
installSignedInAvatar(queryClient);
installPushRefresh(queryClient);
/* THE GESTURES COME BEFORE THE TAP REGISTRY, and the order is load-bearing
   rather than tidy. The swipe's guard swallows the click that ends a drag, and
   it says so with `stopImmediatePropagation` — which stops the listeners
   registered AFTER it on the same node and none before. Registered after the
   registry, the guard would let every drag's release fire the verb under the
   finger: the shape the engine's own guard had, whose `stopPropagation` stopped
   a bubble delegation that no longer exists. */
if (device) {
  installSwipeArbitration(device);
  installDiscoverSwipe(device);
  keepPicturesInPlace(device);
}
/* AND THE PULL, on the scrollport rather than the frame: the gesture is read
   where the scrolling happens, and the indicator it draws sits above it. A
   document without the fragment has neither, and the pull is simply absent. */
const port = document.getElementById("port");
if (port)
  installPullIndicator(port, document.getElementById("ptr"), () =>
    // OVER DÉCOUVRIR A PULL ASKS FOR OTHER TITLES; elsewhere it reads the page again.
    turnShownDeck() ?? queryClient.refetchQueries({ type: "active" }),
  );
// The tap registry, and the verbs registering into it — both before a panel
// can be raised, which is why they sit here and not inside a component.
installVerbs();
installFeatureVerbs(queryClient);
// A NOTIFICATION TAPPED OVER THE OPEN PAGE is a link too: heard as soon as a landing can be made.
installNotificationTap();
installReleasesLookup(queryClient);
installSearchLookup(queryClient);
installByIdLookup(queryClient);
followHeldResults(queryClient);
// The deck is drawn once from the cache, not by React: redrawn when a read lands.
installLandingRedraw(queryClient);
// WHAT THE PRODUCERS NEED, ASKED FOR ONCE THE MOCKS ANSWER. Each feature
// declares its producers' reads beside them; this is only the first asking,
// placed after the mock layer for the reason `refillProducers` gives.
refillProducers?.();
// THE LIVE RELAY, LAST OF THE CACHE'S INSTALLERS AND BEFORE THE RENDER. Two
// things fix its place and neither is a preference:
//
//   AFTER the query client, because it invalidates into it and receives it as
//   an argument — the same reason `installPanelHost(store)` sits after
//   `createStore()`.
//   BEFORE the render, because the first event may arrive before React has
//   committed anything, and a subscription installed inside a component would
//   be a subscription that misses it. It is installed for the document's
//   lifetime, never mounted with a surface: `staleTime: Infinity` with no focus
//   and no reconnect refetch means a query that misses its invalidation is
//   stale for the life of the process (B-154), so a subscription that comes and
//   goes with a page is a subscription that loses data permanently.
installLiveUpdates(queryClient);
// AND A READ THAT GOT NO ANSWER is asked again: the event that asked for it does not come twice.
installFailedReads(queryClient);
// THE PICTURES THAT FAILED WITHOUT THE LINK are asked again once it is back, as the reads are.
onReconnection(askPicturesAgain);
// The sheets a list leads to, read once the list is drawn and the page idle.
installReadAhead(queryClient, history);
// WHAT WAS ASKED FOR BEFORE THIS PAGE LOADED is watched again (a Plex check, a relaunch, a search, a rescrape, a
// command, a cross-seed, the service's restart): once the events it ends by are heard.
resumeAskedOutcomes(queryClient);
resumeAskedRescrapes();
resumeAskedPasswords();
resumeAskedCommands();
resumeAskedCrossSeeds();
void resumeAskedRestart();
installRelay();
// AFTER the relay, because it reconnects one — and it subscribes to the same
// history instance the scroll restoration does, so it inherits that step's own
// ordering constraint.
installRelayRecovery();
// THE UPDATE DISCIPLINE, after everything it could disturb: nothing depends on
// it, so a host it cannot reach takes no other step with it. It does not
// REGISTER the worker — the envelope's inline script does, and why is written
// where that is decided.
installUpdateDiscipline();
// THE OUTBOX, LAST. It reads what survived the previous run and sends it, so it
// must come after everything a departure could touch.
// THE OUTBOX'S JOINS — the cache, the relay and the mock layer's reset. Each names something the queue is forbidden to know, and the
// boot is where facts cross; `outbox-wiring.ts` owns WHAT crosses, this file
// owns WHEN.
installOutboxWiring(queryClient);

ReactDOM.createRoot(mountNode).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      {/* The connection, FIRST, and outside the router on purpose: what the
          interface says about its own liveness is true of every page, and a
          notice mounted per route would come and go with a navigation. */}
      <ConnectionMark />
      <ConnectionNotice />
      <RouterProvider router={router} />
      {/* The frame LAST, so its layers sit after the router's screens in
          document order — which is the order the stacking already assumed when
          the engine drew them after `#shell`. */}
      <Frame />
    </QueryClientProvider>
  </React.StrictMode>,
);
