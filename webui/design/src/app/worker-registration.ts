// The service worker's registration, and the discipline that keeps a cached
// shell from becoming a stale one (L11, MODEL.md § 2 Part 13).
//
// THE DISCIPLINE IS PRODUCTION'S, AND IT IS PROVED (`docs/production/web-ui.md@a50cf558d` § PWA): a check
// on load, on `visibilitychange` and every 15 minutes; the served build compared
// against the built one; a new worker asked to take over, and ONE reload. Two
// things change here, and the second was got WRONG the first time.
//
//   THE SIGNAL — `/build.json` and not `/api/v1/version`, for the reason written
//       at `SERVED_BUILD` below.
//   THE ORDER — and this is the correction. The first version read
//       `registration.waiting` straight after `await registration.update()` and
//       reloaded. `update()` resolves as soon as the new worker begins
//       INSTALLING — before its `install` handler has fetched the document and
//       every bundle — so `waiting` was null, the optional chain swallowed it,
//       and the page reloaded with no swap. After that reload the served build
//       EQUALS the running build, so the comparison returns early and
//       `skip-waiting` is never sent again for the session: the page runs the
//       new build while the OLD worker still controls it, and the new one is
//       parked until every tab closes.
//
//       Production never had that bug because it does not drive the swap from
//       the poll: `updatefound` → `statechange` → `installed` is when a worker
//       is really waiting, and `controllerchange` is when it has really taken
//       over. The reload follows the swap; it does not race it.
//
// AN INSTALLED APPLICATION IS UPDATED ON DEMAND (the operator, 2026-10-04). A tab swaps and reloads by
// itself, as above; an application on the home screen, where a reload under the person's hands is a
// screen that changes by itself, only SAYS a newer version waits — a waiting worker, or a served
// build other than the running one — and Profil's « Mettre à jour » applies it: the waiting worker
// is asked to take over and `controllerchange` reloads, or the page reloads into the newer build.
//
// A TAB WAITS FOR A CALM MOMENT (`app/calm-moment.ts`): the swap and the reload are done at once on a page nobody is
// doing anything on, and wait while a person types, has a window open or an act out. « At once » used to take the text
// being typed with it.
//
// THE LIVE STREAM SAYS WHEN THE SERVER CHANGED: its hello names the commit that answers. A page open through an update
// reconnected to the new server and kept the old interface until its next check, up to fifteen minutes later. A hello
// with another commit is one more occasion to check; the comparison stays the build's, so a server that changed under
// the same interface reloads nothing.
//
// WHY THIS FILE EXISTS AT ALL, GIVEN `index.html` ALREADY REGISTERS. The
// envelope's inline script registers the worker and does nothing else, and it
// has to stay there: the sign-in gate borrows that whole block and is the only
// document a phone reaches before signing in, so registration must work with no
// bundle at all. What the gate cannot do is DISCIPLINE — it has no build
// identity to compare and nothing to reload into. So registration is the
// envelope's and the update is the application's, and neither duplicates the
// other.
//
// IT IS IN `app/` AND NOT UNDER A FEATURE (invariant 10). A worker, an update
// policy and a reload are the frame's; the page one happens to have open when
// the new build lands is not what any of it is about — MODEL Part 13 names this
// the single most likely misplacement of the whole plan.
import { askTheHost } from "../lib/platform-network";
import { readCondition, subscribeToCondition } from "../lib/relay-condition";
import { whenCalm } from "./calm-moment";
import { keepOverReload } from "./kept-over-reload";
import { alreadyInstalled, setUpdateWaiting } from "./install-state";

/** What the running bundle was built from. The build injects it. */
declare const __BUILD_ID__: string;

// WHERE THE HOST PUBLISHES WHAT IT IS SERVING, and why it is not `/api/v1/version`
// as production has it. The mock layer replaces the page's `fetch` and answers
// only the maquette's contract, so a poll under `/api/` would be answered by a
// fixture and could never fail — a check that cannot fail is not a check. The
// address is outside the contract for that reason, and it is asked for through
// `askTheHost` for the same one.
const SERVED_BUILD = "/build.json";

// WHAT ONLY THIS APPLICATION'S SERVER ANSWERS, asked where the build's address answered something else than a build.
const OWN_HEALTH = "/api/v1/health";
const NOT_FOUND = 404;

/** What is remembered of a reload into another application: no build's identity. */
const ANOTHER_APPLICATION = "another-application";

// Production polls every 15 minutes and so does this. It is not a number
// somebody liked: it is the interval an installed application can be left
// running on a phone without the operator ever reloading it by hand.
const EVERY = 15 * 60 * 1000;

let reloading = false;

// WHETHER THE PERSON ASKED FOR THE UPDATE. An installed application swaps and
// reloads on their word only: a swap another client asked for must not reload
// the page under their hands.
let updateAsked = false;

// WHETHER THIS DOCUMENT HAS EVER HAD A CONTROLLER. Read SYNCHRONOUSLY at module
// evaluation, and UPDATED on the first claim — a constant would say « no » for
// the document's whole life, so a page that booted uncontrolled (a first visit,
// or any load after a sign-out unregistered the worker)
// would read every LATER swap as a first claim too, complete the shell, and
// never reload. It self-heals on the next check, which is why this is a `let`
// and not an alarm. `clients.claim()` gives a first worker
// control of a page that loaded without one, which fires `controllerchange` on
// the very first visit of every visitor — so the reload-on-swap must know
// whether this is a first claim or a real swap. Reading it inside a `.then`
// happens to hold today only because `getRegistration()` resolves long before a
// worker finishes installing, and the correctness of the whole guard would rest
// on that race.
let hasEverHadController =
  Boolean(globalThis.navigator?.serviceWorker?.controller);

// WHICH SERVED BUILD THIS SESSION HAS ALREADY RELOADED FOR.
//
// `reloading` alone is not a latch and cannot be one: a reload REPLACES the
// document, so the module is evaluated again and the flag is false again. The
// page then boots, checks, still sees a served build different from its own,
// and reloads — forever. Measured, not imagined: R106 read FIFTEEN loads where
// it expected two, which is why that hold is « and it does not reload again »
// rather than « it reloads ».
//
// A reload loop is the one failure this discipline can produce that is worse
// than staleness: on a design host it is indistinguishable from a host that is
// down. So the latch outlives the document. One reload per served build — if
// the page comes back still not matching, the convergence has failed and that
// needs a person, not another reload.
const RELOADED_FOR = "tm-reloaded-for";

/**
 * Reads which served build this session has already reloaded for.
 *
 * TWO PLACES, AND THE SECOND IS NOT A NICETY. `sessionStorage` is the right
 * home and it THROWS where a browser has site data blocked for the origin — the
 * exact profile on which the first version fell through to an unguarded reload
 * and produced the unbounded loop it excuses itself for. `window.name` survives
 * a same-origin reload, is not gated by storage permissions, and is the
 * standard fallback for precisely this.
 *
 * @returns The remembered build, or null.
 */
function rememberedReload(): string | null {
  try {
    const stored = globalThis.sessionStorage.getItem(RELOADED_FOR);
    if (stored !== null) return stored;
  } catch (unavailable) {
    void unavailable;
  }
  const named = globalThis.window.name;
  return named.startsWith(`${RELOADED_FOR}:`)
    ? named.slice(RELOADED_FOR.length + 1)
    : null;
}

/**
 * Remembers that this session has reloaded for one served build.
 *
 * @param servedBuildIdentity What the host was serving.
 */
function rememberReload(servedBuildIdentity: string): void {
  try {
    globalThis.sessionStorage.setItem(RELOADED_FOR, servedBuildIdentity);
  } catch (unavailable) {
    void unavailable;
  }
  // WRITTEN IN BOTH PLACES, ALWAYS. `window.name` is the only latch that
  // survives where storage throws, and a browser can start refusing storage
  // mid-session — so the fallback is kept current rather than written only once
  // the first write has been seen to fail.
  globalThis.window.name = `${RELOADED_FOR}:${servedBuildIdentity}`;
}

/** Forgets a reload into another application, once this one is served again: put back a second time, it is followed too. */
function forgetAnotherApplication(): void {
  if (rememberedReload() !== ANOTHER_APPLICATION) return;
  try {
    globalThis.sessionStorage.removeItem(RELOADED_FOR);
  } catch (unavailable) {
    void unavailable;
  }
  globalThis.window.name = "";
}

/**
 * Asks the worker to finish caching the shell.
 *
 * WHY THE APPLICATION HAS TO ASK. The worker installs from whichever document a
 * browser had in front of it, and on the design host that is the SIGN-IN GATE —
 * a browser reads the manifest of the page it is on, never one waiting behind a
 * cookie. From the gate the bundles answer 401, because the bundles are the
 * prototype and the prototype is what the password protects. So the install
 * caches the document and tries the rest; this is the moment the rest becomes
 * reachable, because the page making the request is running from it.
 *
 * It is best-effort by design and loud by measurement: nothing here can repair
 * a shell the host will not serve, and what guarantees the shell is whole is
 * R105 reading the cache after boot, not a promise made here.
 *
 * @param container The worker container, or null where there is none.
 */
function completeShell(container: ServiceWorkerContainer | null): void {
  const worker = container?.controller;
  if (!worker) return;
  worker.postMessage("cache-shell");
}

/**
 * Asks the host which build it is serving.
 *
 * @returns The served build's identity; `ANOTHER_APPLICATION` when the address is another's now, its former version
 *     put back: it answers a page here, and does not know this one's server; or null when the host cannot be
 *     reached — which offline is the NORMAL case and must never be read as
 *     « the build changed ».
 */
async function servedBuild(): Promise<string | null> {
  try {
    // `cache: "no-store"` and not a cache-busting query parameter: the worker
    // does not precache this address, but an HTTP cache upstream would happily
    // answer the poll with the answer it gave fifteen minutes ago, and the
    // discipline would then be measuring its own cache.
    const answer = await askTheHost(SERVED_BUILD, { cache: "no-store" });
    if (!answer.ok) return null;
    const body = (await answer.json().catch(() => null)) as { build?: unknown } | null;
    if (typeof body?.build === "string") {
      forgetAnotherApplication();
      return body.build;
    }
    return (await askTheHost(OWN_HEALTH, { cache: "no-store" })).status === NOT_FOUND ? ANOTHER_APPLICATION : null;
  } catch (unreachable) {
    return null;
  }
}

/**
 * Reloads once, into the build the host is serving.
 *
 * ONCE is the whole contract. The check fires on load, on every return to the
 * foreground and on a timer, so a reload that did not latch would fire again
 * from the handler that is still queued behind it — and a reload loop on a
 * design host is indistinguishable from a host that is down.
 *
 * @param registration The worker's registration, whose waiting worker is asked
 *     to take over. Absent when no worker ever installed, in which case the
 *     reload alone is the whole of it.
 */
function askTheWaitingWorkerToTakeOver(
  registration: ServiceWorkerRegistration | null,
): boolean {
  const waiting = registration?.waiting;
  if (!waiting) return false;
  // The page asks; the worker never takes it by itself. That is what
  // `registerType: 'prompt'` means, and `sw.js` holds the other half. The
  // reload then arrives on `controllerchange`, once the swap has HAPPENED.
  waiting.postMessage("skip-waiting");
  return true;
}


function reloadOnce(
  registration: ServiceWorkerRegistration | null,
  servedBuildIdentity: string | null,
): void {
  if (reloading) return;
  if (servedBuildIdentity !== null) {
    if (rememberedReload() === servedBuildIdentity) return;
    rememberReload(servedBuildIdentity);
  }
  reloading = true;
  keepOverReload();
  globalThis.location.reload();
}

/**
 * Reloads into the served build because the person pressed « Mettre à jour ».
 *
 * NOT `reloadOnce`: its latch is there to stop a loop nobody asked for, and a
 * press is the person's word. Latched on the remembered build, a press after
 * a reload that did not converge would return silently — a button that does
 * nothing. The build is still remembered, so the boot after this reload does
 * not reload again by itself.
 *
 * @param served The build the host serves.
 */
function reloadAsked(served: string): void {
  rememberReload(served);
  reloadOnTheirWord();
}

/**
 * Reloads on the person's word, the update offered again: with something unsaved the browser asks first
 * (`app/unload-guard.ts`), and a person who stays is told nothing of it to the page.
 */
function reloadOnTheirWord(): void {
  setUpdateWaiting(reloadOnTheirWord);
  reloading = true;
  keepOverReload();
  globalThis.location.reload();
}

/**
 * Says an installed application has a newer version waiting, and how to apply it — or that none waits.
 *
 * @param registration The worker's registration, or null.
 * @param served The build the host serves, or null when it cannot be reached.
 */
function reportWaitingUpdate(
  registration: ServiceWorkerRegistration | null,
  served: string | null,
): void {
  const waiting = registration?.waiting;
  if (waiting) {
    // ASKED, ON THE PERSON'S WORD: the swap reloads on `controllerchange`, once it has HAPPENED.
    setUpdateWaiting(() => {
      updateAsked = true;
      waiting.postMessage("skip-waiting");
    });
  } else if (served !== null && served !== __BUILD_ID__) {
    setUpdateWaiting(() => reloadAsked(served));
  } else {
    setUpdateWaiting(null);
  }
}

/**
 * Compares what is running against what is served, and acts once.
 *
 * @param registration The worker's registration, or null.
 */
async function checkForUpdate(
  registration: ServiceWorkerRegistration | null,
): Promise<void> {
  if (reloading) return;
  // Ask the worker to look for a new script REGARDLESS of the comparison
  // below: the two are different questions, and a worker that has quietly
  // stopped updating is the failure this half exists to prevent. A worker that
  // is ALREADY waiting is asked to take over here — `updatefound` fired while
  // this page was in the background, or before the listener was installed.
  await registration?.update().catch(() => undefined);
  if (alreadyInstalled()) {
    const installed = await servedBuild();
    // NO SERVER IS LEFT FOR THIS PAGE, and Profil offers no update into another application: it reloads by itself.
    if (installed === ANOTHER_APPLICATION) whenCalm("reload", () => reloadOnce(registration, installed));
    // INSTALLED: said, never done by itself — the person applies it from Profil.
    else reportWaitingUpdate(registration, installed);
    return;
  }
  // A TAB: ASKED, AND THE COMPARISON STILL RUNS. Returning once the waiting
  // worker is asked would mean that one which never activates — a broken
  // `message` handler, storage refusing `skipWaiting` — makes every later check
  // return at that same line, and the build comparison never runs again for
  // the page. That is the « never converges for the session » failure this
  // file was repaired for, relocated.
  if (registration?.waiting) whenCalm("swap", () => void askTheWaitingWorkerToTakeOver(registration));
  const served = await servedBuild();
  // Unreachable, or serving what is already running: nothing to do. The first
  // is the ordinary offline case, and treating it as a change would reload the
  // application every fifteen minutes on a phone with no signal.
  if (served === null || served === __BUILD_ID__) return;
  // THE BUILD MOVED AND NO WORKER IS WAITING — which happens when there is no
  // worker at all (a plain preview, a browser without support) or when its
  // install is still running. Reloading is right in the first case and harmless
  // in the second: the reload fetches the new document from the network, and
  // the swap arrives on `controllerchange` when the install finishes.
  whenCalm("reload", () => reloadOnce(registration, served));
}

/**
 * Installs the update discipline. Called once, from the boot.
 *
 * REGISTRATION IS NOT DONE HERE — the envelope's inline script owns it, so that
 * the sign-in gate, which has no bundle, is installable too. This waits for
 * whatever that script produced and then disciplines it. When there is no
 * worker at all (a plain static preview, a browser without support) the
 * comparison still runs and still reloads into a new build: the discipline is
 * about the BUILD, and the worker is only what makes the old one persist.
 */
export function installUpdateDiscipline(): void {
  const container = globalThis.navigator?.serviceWorker ?? null;
  const ready: Promise<ServiceWorkerRegistration | null> = container
    ? container.getRegistration().then((found) => found ?? null, () => null)
    : Promise.resolve(null);

  void ready.then((registration) => {
    const check = () => void checkForUpdate(registration);
    check();
    // The bundles, which the install could not reach. A worker that is not yet
    // controlling this page will control the next load, and the shell is
    // completed then — there is nothing to retry here.
    completeShell(container);
    // On every return to the foreground. `visibilitychange` and not `focus`:
    // an installed application on a phone is switched away from and back to,
    // and it is never focused in between.
    globalThis.document.addEventListener("visibilitychange", () => {
      if (globalThis.document.visibilityState === "visible") check();
    });
    globalThis.setInterval(check, EVERY);
    // At each hello naming another server than the last one did, the first included: a page whose first check met a
    // server being replaced learns here that it is back.
    let answeredBy: string | null = readCondition().buildCommit;
    subscribeToCondition(() => {
      const { buildCommit } = readCondition();
      if (buildCommit === answeredBy) return;
      answeredBy = buildCommit;
      check();
    });

    // A WORKER THAT BECOMES WAITING WHILE THIS PAGE IS OPEN. This is the event
    // production drives the swap from, and the one the first version of this
    // file did without: `update()` resolves when a worker starts INSTALLING,
    // and only `statechange` says when it is really waiting.
    registration?.addEventListener("updatefound", () => {
      const arriving = registration.installing;
      arriving?.addEventListener("statechange", () => {
        if (arriving.state !== "installed") return;
        // No controller means this is the FIRST worker, not a replacement:
        // nothing to swap, and `clients.claim()` will take it from here.
        if (!globalThis.navigator.serviceWorker.controller) return;
        if (alreadyInstalled()) return reportWaitingUpdate(registration, null);
        whenCalm("swap", () => void askTheWaitingWorkerToTakeOver(registration));
      });
    });
    // A worker that took over while the page was open — another client asked
    // for the swap — means the shell under this page has changed.
    //
    // THE GUARD IS NOT OPTIONAL AND IT IS EASY TO MISS. `clients.claim()` in
    // the worker's `activate` makes the FIRST worker take over pages that were
    // loaded without one, which fires `controllerchange` on the very first
    // visit of every visitor. Unguarded, this listener would reload the
    // application once on first load, every time. A first claim is not an update; only a
    // swap under a page that already HAD a controller is.
    container?.addEventListener("controllerchange", () => {
      if (!hasEverHadController) {
        // A FIRST CLAIM, NOT AN UPDATE — and the moment the shell can finally
        // be completed. `completeShell` returns silently when there is no
        // controller, so on a load where the worker activates after the boot
        // (a fresh profile) nothing would ever have
        // asked it to cache anything for the whole session.
        completeShell(container);
        hasEverHadController = true;
        return;
      }
      // AN INSTALLED APPLICATION RELOADS ON THE PERSON'S WORD ONLY. A swap
      // another client asked for leaves this page as it is; the next check
      // says whether a newer build waits, and Profil offers it.
      if (alreadyInstalled() && !updateAsked) return check();
      // No served build to latch on: a swap under a live page is a one-off
      // event and not a state that could repeat on the next boot.
      // Asked by the person, the reload is awaited; otherwise it waits for a calm moment.
      if (updateAsked) reloadOnTheirWord();
      else whenCalm("reload", () => reloadOnce(registration, null));
    });
  });
}
