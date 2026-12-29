// THE ENTRY — the splash, the sign-in gate and the install proposal.
//
// `MODEL.md` § 2 Part 9. All three were engine LOGIC over static markup
// (`engine/legacy.js@c0a5062ac`, lines 9678–9915), and it was the LOGIC that had to move: §17 redraws
// the gate for Plex SSO and could not while the gate was engine code, because
// D5 allowed no addition there.
//
// THE MARKUP STAYS IN `index.html`, AND THAT IS A DECISION WITH TWO REASONS,
// one per surface.
//
//   THE SPLASH is on screen from the FIRST PAINTED FRAME. A browser paints what
//   it has parsed so far, and the markup is first in the frame for exactly that
//   reason; drawn by React it would appear only once the bundle it exists to
//   cover has already run, which is the property inverted rather than moved.
//
//   THE SIGN-IN GATE is EXTRACTED by `webui/serve.py`
//   (`login:markup:start…end`) and served as the design host's own password
//   page. A component would leave that host with a second copy to keep in step,
//   and the extraction exists precisely so there is not one: the file's own
//   comment records that both halves were retyped once and both times the copy
//   rendered correctly while the reference was broken.
//
// The install proposal's markup could move and does not in this wave: it is the
// one piece of the entry that neither a server nor the first paint pins, so it
// is the one that can move at any time, and moving it is forty lines of copy
// into `fr.json` for no property this lot owes. WHO IS PROPOSED IT, AND WHEN, is
// `install-state.ts`'s: once, right after the first sign-in.
import { emptyForm, forgetPlace, installGate, keepPlace, leaveAccount, restGate, sayReason, SIGN_OUT_DONE, SIGN_OUT_UNCONFIRMED } from "./gate";
import { hideLayers } from "./layers";
import i18next from "../i18n";
import { forgetOutbox, keptByOtherTabs } from "./outbox";
import { onOtherTab, tellOtherTabs, type TabNews } from "./session-tabs";
import { store } from "../lib/store-access";
import { bridge, panel, toast } from "../lib/shell-doors";
import { addressSeam } from "../lib/addresses";
import { navigationState } from "../lib/navigation-entry";
import { onSessionLost, onSessionLostBecause, readAgain, sharedQueryClient } from "../lib/query-client";
import { speakAsNobody } from "../lib/account";
import { forgetDrafts } from "../lib/screen-draft";
import { fly } from "../lib/acts-in-flight";
import { sendHeldActs } from "../lib/held-actions";
import { beginSessionClosing, sessionClosing } from "../lib/session-closing";
import { whileTaken } from "../lib/act-taken";
import { SIGN_OUT } from "../lib/sign-out-act";
import { forgetAskedOutcomes } from "../lib/asked-outcomes";
import { rememberSignedOut, revokeThisDevice } from "../features/account/push-device";
import {
  alreadyInstalled,
  captureInstallEvent,
  forgetInstallEvent,
  promptInstall,
  proposeAfterSignIn,
  takeSignedIn,
  type InstallPlatform,
  type InstallPrompt,
} from "./install-state";

/** How long a full load is BUDGETED for — the bar's pace, never a floor. */
const STARTUP_MS = 5000;
/** How long after a sign-in the install proposal waits: after the startup screen, never over it. */
const PROPOSE_AFTER_MS = 1200;

let finish: (() => void) | null = null;

function node(selector: string): HTMLElement | null {
  return document.querySelector<HTMLElement>(selector);
}

/**
 * Shows the startup screen, restarting its bar from zero.
 *
 * The restart is the whole of why this is not a `hidden = false`: shown
 * twice, the bar would otherwise start where the previous visit stopped it. Reflow between the two writes, or the browser coalesces
 * them and the animation never restarts.
 */
export function showStartup(): void {
  const screen = node("#splash");
  if (!screen) return;
  screen.hidden = false;
  const bar = screen.querySelector<HTMLElement>(".splashbar i");
  if (bar) {
    bar.style.animation = "none";
    void bar.offsetWidth;
    bar.style.animation = "";
  }
}

export function hideStartup(): void {
  const screen = node("#splash");
  if (screen) screen.hidden = true;
}

/**
 * Covers a wait with the startup screen until the wait resolves.
 *
 * WHAT IT COVERS is one gap: between asking for the application and having an
 * interface. What ENDS it is the interface being there — never a timer. Held on
 * a timer once, the bar filled while the document downloaded and then RESTARTED
 * from zero in a document that was already rendered.
 *
 * Args:
 *     duration: Passed only where the wait is PLAYED rather than observed — the
 *         sign-in inside the prototype, which fetches nothing and has to show
 *         what the real one looks like.
 */
export function coverLoading(duration = STARTUP_MS): void {
  showStartup();
  void new Promise<void>((resolve) => {
    finish = resolve;
  }).then(hideStartup);
  window.setTimeout(() => loadingDone?.(), duration);
}

declare global {
  interface Window {
    /** Whatever really knows the interface is ready calls this. */
    __loadingDone?: () => void;
    /** The entry's verbs. */
    __entry?: {
      showSignIn: (withError: boolean, silent?: boolean, reason?: string) => void;
      hideSignIn: (silent?: boolean) => void;
      signOut: () => Promise<void>;
      coverLoading: (duration?: number) => void;
      showStartup: () => void;
      hideStartup: () => void;
      showInstall: (platform: InstallPlatform) => void;
      hideInstall: () => void;
      alreadyInstalled: () => boolean;
    };
  }
}

/** Whatever really knows the interface is ready calls this — filled at install. */
export let loadingDone: Window["__loadingDone"];
/** The entry's verbs — filled at install. */
export let entry: Window["__entry"];

/**
 * Shows or hides the unauthenticated entry screen.
 *
 * The prototype holds NO credentials. The screen exists to be judged as a
 * surface; who may see it is decided by the server that serves this file. A
 * password written into a page is readable by everyone the page reaches, which
 * is the opposite of what a password is for.
 *
 * The gate sits on a real path (D1). It is not a page — it is a layer covering
 * everything — but it is what one SEES, and every screen owes an address. The
 * refusal is a STATE of that address, not a second one: it is not a place
 * anyone links to. Written in REPLACE, because signing in is not a step of the
 * walk one goes back through.
 *
 * Args:
 *     withError: True to show the refusal state.
 *     silent: True when the gate is raised without touching history, so the
 *         address must not move. It used to be the engine's own `pilotage` latch, read from
 *         inside this function; it crosses as an ARGUMENT now, because the flag
 *         is the engine's and the function is not.
 */
export function showSignIn(withError: boolean, silent = false, reason?: string): void {
  const gate = node("#login");
  const refusal = node("#loginerr");
  if (gate) gate.hidden = false;
  restGate(withError);
  // WHY THE GATE IS UP — and no line at all for a plain visit, which also takes a previous reason down.
  sayReason(reason);
  if (refusal) refusal.hidden = !withError;
  // WHOEVER STANDS AT THE GATE STARTS FROM AN EMPTY FORM: what was typed in it is the person's who typed it.
  emptyForm();
  if (silent) return;
  // THE PLACE IS KEPT BEFORE THE ADDRESS BECOMES THE GATE'S, so the sign-in
  // returns to it (the deep link is kept). Not the gate's own address: a gate
  // raised over itself would forget where the person was.
  if (location.pathname !== addressSeam.signInPath)
    keepPlace(location.pathname + location.search);
  try {
    bridge.replace(
      navigationState(),
      addressSeam.signInPath,
    );
  } catch (error) {
    // ENGLISH, and not in `fr.json`: a console message is a tool message.
    console.error("sign-in gate: navigation write failed", error);
  }
}

/** Takes the gate off, and the address with it. */
export function hideSignIn(silent = false): void {
  const gate = node("#login");
  const wasShown = gate !== null && !gate.hidden;
  // A GATE LIFTED WITH NO SIGN-IN finds the reads as a session's end left them: closed.
  if (readAgain()) void sharedQueryClient?.resetQueries();
  if (gate) gate.hidden = true;
  const refusal = node("#loginerr");
  if (refusal) refusal.hidden = true;
  sayReason(undefined);
  // The address follows the screen off, so the gate does not stay in the bar
  // over the application it has just let through.
  if (!wasShown || silent) return;
  try {
    bridge.replace(
      navigationState(),
      addressSeam.compose(store.read().state),
    );
  } catch (error) {
    console.error("sign-in release: navigation write failed", error);
  }
}

/**
 * Ends the session and lands on the entry screen.
 *
 * The session is v1's cookie and v1's to end, so v1 is asked to drop it FIRST
 * and the screen only reflects what has already happened. Showing the entry
 * form over a session that is still valid would be a lie the next reload
 * exposes — so when v1 never confirms (no answer twice, or a refusal), the
 * entry form still comes up, because a design reference with no server behind
 * it must not dead-end on a refused sign-out, but it SAYS the sign-out is not
 * confirmed (`SIGN_OUT_UNCONFIRMED`) instead of pretending.
 */
export async function signOut(): Promise<void> {
  // ONE SIGN-OUT, SAID UNDER WAY (`lib/acts-in-flight.ts`): it revokes the device, ends the session and empties
  // the caches before the gate comes up, and its button kept « Se déconnecter » through all of it.
  // AND SAID ON SCREEN: asked from the avatar's panel, which closes, nothing told that it was under way — the
  // account stayed drawn for as long as a slow network took.
  await whileTaken(SIGN_OUT, i18next.t("screens.accountPage.signingOut"), null, () => fly(SIGN_OUT, "", signedOut));
}

/** The sign-out itself, from the panel closed to the gate shown. */
async function signedOut(): Promise<void> {
  // FROM HERE NO REFUSAL IS AN EXPIRY: the session ends because it was asked to.
  beginSessionClosing();
  tellOtherTabs("signing-out");
  panel.close();
  // WHICH DEVICE THIS BROWSER WAS, before the session and the worker go: v1 stops sending to it with
  // the session, and the next sign-in registers it again (`features/account/push-device.ts`).
  rememberSignedOut();
  // WHAT WAITS OUT ITS « Annuler » LEAVES WITH THE SESSION STILL OPEN: it was said taken.
  await Promise.all([sendHeldActs(), otherTabsSent()]);
  // THIS DEVICE'S PUSH GOES BEFORE THE LOGOUT, while the session can still ask for it: a logout that
  // never reaches v1 (row 459: an iPhone standalone PWA sent nothing) would otherwise leave the
  // subscription live for notifications nobody signed in is meant to receive. Best-effort and bounded.
  await revokeThisDevice();
  const confirmed = await endServerSession();
  if (!confirmed) tellOtherTabs("unconfirmed");
  // AND THE CACHED SHELL GOES WITH THE SESSION. Before L11 the worker cached
  // one page — the offline notice — and signing out left nothing behind. It now
  // caches the DOCUMENT and every bundle, taken from an AUTHENTICATED context,
  // and a cache outlives a cookie: sign in on a phone, sign out, hand it over,
  // turn the radio off, and the whole password-protected prototype renders from
  // disk with no session at all. Online it still answers 401, so the bypass
  // would cost exactly one toggle of airplane mode.
  //
  // The worker is unregistered as well as emptied. A worker left registered
  // re-caches the shell the moment anyone signs in again, and the point is that
  // what is on this device belongs to the session that put it there.
  await forgetTheCachedShell();
  // AND THE QUEUE. A mutation that outlives a cookie is the same finding as a
  // cache that does, one artefact along: queued offline by one operator, it
  // would otherwise depart under the next one's session.
  await forgetOutbox();
  // AND WHAT A SCREEN HELD UNSAVED: a sign-out is a leave, and its drafts go with it.
  forgetDrafts();
  forgetAskedOutcomes();
  // AND THE ACCOUNT'S LANGUAGE. Nobody is signed in any more, so the sign-in
  // page speaks the browser's (before sign-in, the browser's).
  speakAsNobody();
  // AND WHAT THE ACCOUNT READ: the frame behind the gate held it all, ready for whoever signs in next.
  leaveAccount();
  showSignIn(false, false, confirmed ? undefined : SIGN_OUT_UNCONFIRMED);
  // A SIGN-OUT IS A LEAVE, not a lost session: whoever signs in next starts at
  // their own entry page, not at the place the previous person left.
  forgetPlace();
}

/** How long a sign-out waits for what the other tabs send, and how often it looks. */
const OTHER_TABS_WAIT_MS = 3_000;
const OTHER_TABS_LOOK_MS = 50;

/** Waits until no other tab keeps a choice it was told, before the session that made it ends; within a bound. */
async function otherTabsSent(): Promise<void> {
  const until = Date.now() + OTHER_TABS_WAIT_MS;
  while (await keptByOtherTabs() && Date.now() < until)
    await new Promise((resume) => setTimeout(resume, OTHER_TABS_LOOK_MS));
}

/**
 * Follows a sign-out asked for in another tab, by the rules of the tab that asks: what was said taken is sent while the
 * session is open, what was typed goes, and the sign-in page gives no reason.
 *
 * @param news What that tab told.
 */
async function followOtherTab(news: TabNews): Promise<void> {
  if (news === "unconfirmed") {
    if (sessionClosing()) sayReason(SIGN_OUT_UNCONFIRMED);
    return;
  }
  if (news === "confirmed") {
    if (sessionClosing()) sayReason(SIGN_OUT_DONE);
    return;
  }
  // THIS TAB SIGNS OUT TOO, or follows already.
  if (sessionClosing()) return;
  beginSessionClosing();
  await sendHeldActs();
  await forgetOutbox();
  forgetDrafts();
  forgetAskedOutcomes();
  landOnGate();
  // ITS CONNECTION MAY HAVE BEEN CUT FIRST, and the page taken for one whose session expired.
  sayReason(undefined);
  forgetPlace();
}

/**
 * Asks v1 to end the session, once more when the network dropped the request.
 *
 * `keepalive` lets the request outlive the page, which an installed iPhone application can be
 * closed or suspended under. A refusal is not retried: the server answered. A 401 counts as
 * ended: there is no session left to close.
 *
 * @returns True when v1 confirmed the session is over.
 */
async function endServerSession(): Promise<boolean> {
  for (let attempt = 0; attempt < 2; attempt += 1) {
    try {
      const answer = await fetch("/api/v1/auth/logout", { method: "POST", keepalive: true });
      return answer.ok || answer.status === 401;
    } catch (error) {
      void error;
    }
  }
  return false;
}

/**
 * Empties the offline shell and unregisters the worker that fills it.
 *
 * Every step is best-effort and independent: a browser that refuses the Cache
 * API must still get the unregister, and a failure here must never stop a
 * sign-out — refusing to sign out because a cache would not clear is the worse
 * of the two failures.
 */
async function forgetTheCachedShell(): Promise<void> {
  try {
    if ("caches" in globalThis) {
      const names = await caches.keys();
      await Promise.allSettled(
        names.filter((name) => name.startsWith("tm-shell-"))
          .map((name) => caches.delete(name)),
      );
    }
  } catch (refused) {
    void refused;
  }
  try {
    const registrations =
      (await globalThis.navigator?.serviceWorker?.getRegistrations()) ?? [];
    await Promise.allSettled(
      registrations.map((registration) => registration.unregister()),
    );
  } catch (refused) {
    void refused;
  }
}

/* ── The install proposal — two platforms, two paths ─────────────────
   Android and desktop fire `beforeinstallprompt`, which a page may capture and
   replay on a gesture. iOS Safari fires NOTHING: there is no event to wait for
   and no API to call, so the only honest thing a page can do is explain the
   manual route. A single banner saying « installez-moi » on both would be a
   dead end on one of them. It is PROPOSED once, right after the first sign-in
   (`install-state.ts` holds when and to whom); the same two paths live on in
   Profil for whoever dismissed it. */

export function showInstall(platform: InstallPlatform): void {
  const bar = node("#installbar");
  const onIOS = platform === "ios";
  if (bar) bar.hidden = false;
  const subtitle = node("#installsub");
  const steps = node("#installsteps");
  const go = node("#installgo");
  if (subtitle) subtitle.hidden = onIOS;
  if (steps) steps.hidden = !onIOS;
  if (go) go.hidden = onIOS;
}

export function hideInstall(): void {
  const bar = node("#installbar");
  if (bar) bar.hidden = true;
}

export { alreadyInstalled };

/**
 * Proposes the install once the interface is there after a sign-in.
 *
 * Never over the entry screen: there is nothing to install yet, and the banner would cover the only field
 * on it — so a proposal that finds the gate up is not made, and nothing is marked.
 */
function proposeInstall(): void {
  proposeAfterSignIn((platform) => {
    const gate = node("#login");
    if (gate && !gate.hidden) return false;
    showInstall(platform);
    return true;
  });
}

/**
 * Lands the interface on the entry gate once its session is gone.
 *
 * A SESSION GONE UNDER THE INTERFACE — expired, or ended by an Admin's cut
 * (the operator, 2026-10-04) — leaves nothing it drew as the account's any
 * more, so all of it is emptied, and the next sign-in reads again. WHAT WAS TYPED AND NOT SAVED STAYS for
 * the same person signing in again; another one starts from a fresh document (`gate.ts`, `land`). Does nothing when
 * the gate is already up. A named function rather than a closure in
 * `installEntry`, so the exits rule's upward scan stops at its own body and
 * does not read the later install timer as a wait after this `close()`.
 */
function landOnGate(): void {
  const gate = node("#login");
  if (gate && !gate.hidden) return;
  // EVERY LAYER, AND WITHOUT A STEP OF HISTORY: a close that unwinds its entry lands after the gate has written
  // its address, and takes that address off again.
  hideLayers();
  toast?.hide();
  // NOBODY IS SIGNED IN: the gate speaks the browser's language, as after a sign-out.
  speakAsNobody();
  showSignIn(false);
  leaveAccount();
}

/**
 * Installs the entry: the gate's submit, the install proposal's two paths, and
 * the seam the shell says all of it through.
 *
 * Called once, from the frame, after the document is parsed.
 */
export function installEntry(): void {
  loadingDone = () => {
    finish?.();
    finish = null;
    hideStartup();
  };

  // THE GATE'S TWO DOORS, Plex first (`./gate`). What follows a sign-in: the
  // interface is not there yet, and the wait is covered rather than left blank —
  // by the same screen, ended the same way, as the one a cold load puts up.
  installGate(() => {
    hideSignIn();
    coverLoading();
    window.setTimeout(proposeInstall, PROPOSE_AFTER_MS);
  }, async () => {
    const confirmed = await endServerSession();
    if (confirmed) tellOtherTabs("confirmed");
    return confirmed;
  });

  onSessionLost(landOnGate);
  onSessionLostBecause(sayReason);
  onOtherTab((news) => void followOtherTab(news));

  node("#installclose")?.addEventListener("click", () => {
    hideInstall();
  });

  node("#installgo")?.addEventListener("click", async () => {
    hideInstall();
    // The captured event is REPLAYED here, on a gesture, which is the only
    // moment a browser accepts it. It can be used exactly once.
    const choice = await promptInstall();
    if (choice === "unavailable") {
      toast?.show({
        message: i18next.t("message.installRequested"),
      });
      return;
    }
    toast?.show({
      message: i18next.t(
        choice === "accepted" ? "message.installing" : "message.installRefused",
      ),
    });
  });

  window.addEventListener("beforeinstallprompt", (event) => {
    // Kept, and the browser's own proposal taken out of the way.
    captureInstallEvent(event as InstallPrompt);
  });

  window.addEventListener("appinstalled", () => {
    forgetInstallEvent();
    hideInstall();
    toast?.show({ message: i18next.t("message.installed") });
  });

  // THE SIGN-IN PAGE IS A DOCUMENT OF ITS OWN: after it the application boots from scratch, and the mark
  // it leaves is how this boot knows a person has just signed in.
  if (takeSignedIn()) window.setTimeout(proposeInstall, PROPOSE_AFTER_MS);

  entry = {
    showSignIn,
    hideSignIn,
    signOut,
    coverLoading,
    showStartup,
    hideStartup,
    showInstall,
    hideInstall,
    alreadyInstalled,
  };
}
