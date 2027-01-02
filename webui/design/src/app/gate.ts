// THE GATE'S TWO WAYS IN — Plex first, the password behind a disclosure (§ 17;
// round 8 Q10 = B; F47).
//
// OUTSIDE THE HOST'S EXTRACTION, by construction: the design host builds its
// own password page from `index.html`'s `login:markup` region and the
// stylesheet's `login:*` regions, byte for byte (R72's bridge). Nothing here is
// in either: the Plex block is built into the prototype's gate at run time,
// from `fr.json`, and styled by the utilities, so the host's page is unchanged.
//
// EVERY LOGIN IS AN E-MAIL (the operator, 2026-10-03). A Plex identity with
// access to the managed server signs in by Plex only; the server's owner keeps
// a fallback password, and a local account has nothing but its password. When
// Plex does not answer, the disclosure opens by itself: the password is the
// door of last resort.
//
// NO REFUSAL TELLS WHICH E-MAILS THE SERVER KNOWS (O-K1-4): an unknown e-mail,
// a wrong password, a Plex-linked account's password, a Plex identity without
// access to the server — one refusal, one sentence. Which door is whose is
// said BEFORE anything is tried, as neutral guidance under the two doors.
//
// THE PLEX PIN RUNS ON THE SERVER (round 4 P-2 = B): `startPlexSignIn` answers
// a PIN and Plex's page, the gate opens the page and asks `signInWithPlex`
// once a second while the PIN is unclaimed (202), its wait drawn with a way
// back to the page and a way out.
//
// EVERY REFUSAL IS SAID FROM `fr.json` BY ITS CODE (gap G-1), never from the
// wire's English.
//
// IN THE READER'S LANGUAGE: before sign-in, the browser's (OPEN-2 B). Every
// element built here carries the key of its words (`data-words`), as the
// markup's own do, so a change of language words the whole gate again.
//
// THE GATE READS NO RIGHT ITSELF: after a sign-in the frame reads the account,
// and the account's entry page is where it lands (round 10 Q7) — unless the
// gate came up over a place the account opens, which is where it returns (the
// operator, 2026-10-04: the deep link is kept after sign-in).
import { releaseUnloadGuard } from "./unload-guard";
import { CancelledError } from "@tanstack/react-query";
import i18next from "i18next";

import { entryPageFor, opensFor, rowFor } from "./navigation";
import { addressSeam, NOT_FOUND_PAGE } from "../lib/addresses";
import type { Rights } from "../lib/rights";
import { rightsOf } from "../lib/rights";
import { forgetRemote } from "../features/playback/remote-session";
import { forgetServerState, postJson, readAgain, sharedQueryClient, signedInId } from "../lib/query-client";
import { landSignedIn } from "./frame-verbs";
import type { Schemas } from "../lib/contract-schemas";
import { refusalWords } from "../lib/refusal";
import { followTheSignedIn } from "../lib/account";
import { installPushRefresh } from "../features/account/push-device";
import {
  actionButton,
  crossReferenceLink,
  passwordReveal,
  passwordRevealField,
  passwordRevealHost,
} from "../ui/variants";
import { icons } from "./icons";
import { markSignedIn } from "./install-state";
import { forgetOutbox } from "./outbox";
import { svgIcon } from "../lib/markup-text";
import { ACCOUNT_KEY } from "../lib/query-keys";

// The statuses the two doors answer with.
const PENDING = 202;
const UNREACHABLE = 503;
// From here up the answer is a failure of the service, not a judgement on what was sent.
const SERVER_ERROR = 500;

/** The code a problem body carries, when it carries one. */
const refusalCodeOf = (body: unknown): string | undefined => {
  const code = (body as { code?: unknown } | undefined)?.code;
  return typeof code === "string" ? code : undefined;
};
// A sign-in refused, whichever door it came by.
const REFUSED = "auth.refused";
// plex.tv not answering: the door's own « Plex does not answer » line says it, never the refusal line.
const PLEX_DOWN = "plex.unreachable";
// How often an unclaimed PIN is asked about: at most once a second (NE-DOIT-PAS-8).
const POLL_EVERY = 1000;

/** What the gate needs from the entry: how a sign-in ends. */
type Ending = () => void;

let ending: Ending = () => {};

// THE PLACE THE GATE CAME UP OVER, kept until the next sign-in takes it.
let keptPlace: string | null = null;

/**
 * Keeps the address the gate is about to replace, so a sign-in returns there.
 *
 * @param address The same-origin path and query the person was at.
 */
export function keepPlace(address: string): void {
  keptPlace = address;
}

/** Forgets the place kept: a sign-out is a leave, and the next person starts at their own entry. */
export function forgetPlace(): void {
  keptPlace = null;
}

// WHO WAS SIGNED IN BEFORE THE GATE CAME UP, so the next sign-in knows whether it is the same person.
let leaver: string | undefined;

/**
 * Empties the interface of what the ended session read, and keeps who held it.
 *
 * The frame stays mounted behind the gate: nothing of it asks the server again until the next sign-in.
 */
export function leaveAccount(): void {
  leaver = signedInId() ?? leaver;
  forgetServerState();
  forgetRemote();
}

/**
 * Takes the place kept, if a signed-in account may return to it.
 *
 * ONLY A SAME-ORIGIN PATH, though the entry keeps nothing else: a scheme, a
 * `//host` or a backslash would make the landing a redirect somewhere else.
 * The sign-in screen, an address nobody serves and a page the account does not
 * open are no place to return to.
 *
 * @param rights What the account just signed in may do.
 * @returns The page and its dials, or null to land on the entry page.
 */
function takePlace(rights: Rights): { page: string; dials: Record<string, string> } | null {
  const place = keptPlace;
  keptPlace = null;
  if (place === null || !/^\/(?![/\\])[^\\\u0000-\u001f]*$/.test(place)) return null;
  const queryAt = place.indexOf("?");
  const destination =
    queryAt < 0
      ? addressSeam.parse(place, "")
      : addressSeam.parse(place.slice(0, queryAt), place.slice(queryAt));
  if (destination.signIn || destination.notFound !== undefined) return null;
  if (destination.page === NOT_FOUND_PAGE) return null;
  const row = rowFor(destination.page);
  if (row === undefined || !opensFor(row, rights)) return null;
  return { page: destination.page, dials: destination.dials };
}

/**
 * Words one element of the gate, and keeps its key beside it so a change of
 * language words it again (`i18n/index.ts`'s `wordMarkup`).
 *
 * @param element The element.
 * @param key Its words' key under `screens.gate`.
 */
function worded(element: HTMLElement, key: string): void {
  element.dataset.words = `screens.gate.${key}`;
  element.textContent = i18next.t(element.dataset.words);
}

/** An element of the gate, by its selector. */
function node<Element extends HTMLElement>(selector: string): Element | null {
  return document.querySelector<Element>(selector);
}

/**
 * The Plex block, built once into the gate, before the password form.
 *
 * @returns The block.
 */
function plexBlock(): HTMLElement | null {
  const existing = node<HTMLElement>('[data-part="login/plex"]');
  if (existing) return existing;
  const gate = node("#login");
  const form = node("#loginform");
  if (!gate || !form) return null;
  const say = worded;
  const block = document.createElement("div");
  block.className = "logincard";
  block.dataset.part = "login/plex";
  const plex = document.createElement("button");
  plex.type = "button";
  plex.className = "loginsubmit";
  plex.dataset.part = "login/plex-submit";
  say(plex, "plex");
  const unreachable = document.createElement("p");
  unreachable.className = "loginerr";
  unreachable.dataset.part = "login/plex-unreachable";
  say(unreachable, "plexUnreachable");
  unreachable.hidden = true;
  const refusal = document.createElement("p");
  refusal.className = "loginerr";
  refusal.dataset.part = "login/plex-refusal";
  refusal.setAttribute("role", "status");
  refusal.hidden = true;
  block.append(plex, unreachable, refusal, pendingBlock(say));
  const disclosure = document.createElement("button");
  disclosure.type = "button";
  disclosure.className = `${actionButton({ kind: "cardFoot" })} ${crossReferenceLink()}`;
  disclosure.dataset.part = "login/password-disclosure";
  say(disclosure, "usePassword");
  disclosure.setAttribute("aria-controls", "loginform");
  const doors = document.createElement("p");
  doors.className = "loginsub";
  doors.dataset.part = "login/doors";
  say(doors, "doors");
  block.append(disclosure, doors);
  gate.insertBefore(block, form);
  plex.addEventListener("click", () => void signInWithPlex());
  disclosure.addEventListener("click", () =>
    setPasswordOpen(form.hidden !== false),
  );
  loginByEmail(form);
  passwordRevealButton(form);
  return block;
}

/**
 * The Plex wait: what is awaited, the way back to Plex's page, and the way out.
 *
 * @param say Words one element of the gate, by key.
 * @returns The block, hidden until a PIN is unclaimed.
 */
function pendingBlock(say: (element: HTMLElement, key: string) => void): HTMLElement {
  const pending = document.createElement("div");
  pending.dataset.part = "login/plex-pending";
  pending.setAttribute("role", "status");
  pending.hidden = true;
  const words = document.createElement("p");
  words.className = "loginsub";
  say(words, "plexPending");
  const reopen = document.createElement("a");
  reopen.className = `${actionButton({ kind: "cardFoot" })} ${crossReferenceLink()}`;
  reopen.dataset.part = "login/plex-reopen";
  reopen.target = "_blank";
  reopen.rel = "noopener";
  say(reopen, "plexReopen");
  const cancel = document.createElement("button");
  cancel.type = "button";
  cancel.className = actionButton({ kind: "cardFoot" });
  cancel.dataset.part = "login/plex-cancel";
  say(cancel, "plexCancel");
  cancel.addEventListener("click", () => stopPlex());
  pending.append(words, reopen, cancel);
  return pending;
}

/**
 * Says the password form's identifier is the account's e-mail.
 *
 * AT RUN TIME, NOT IN THE MARKUP: the form is the region the design host
 * extracts byte for byte (R427), so its words are set here, from `fr.json`.
 *
 * @param form The password form.
 */
function loginByEmail(form: HTMLElement): void {
  const field = form.querySelector<HTMLInputElement>('input[name="username"]');
  if (!field) return;
  field.type = "email";
  // THE GATE SAYS ITS OWN REFUSALS: the browser's bubble would stop the submit
  // before the gate's words could be said.
  (form as HTMLFormElement).noValidate = true;
  const label = field.closest("label")?.querySelector("span");
  if (label) worded(label, "email");
}

/**
 * Puts the show/hide button on the password field.
 *
 * AT RUN TIME, NOT IN THE MARKUP, for the reason `loginByEmail` gives: the form is the region the design
 * host extracts byte for byte (R427). The field is wrapped where it stands, never rebuilt — its value, its
 * focus and its caret are the same node's throughout — and its label is pointed at by `aria-labelledby`,
 * so the button inside the label does not become part of the field's name.
 *
 * @param form The password form.
 */
function passwordRevealButton(form: HTMLElement): void {
  const field = form.querySelector<HTMLInputElement>('input[name="password"]');
  if (!field || form.querySelector('[data-part="login/password-reveal"]')) return;
  const label = field.closest("label")?.querySelector("span");
  if (label) {
    label.id = "loginpasswordlabel";
    field.setAttribute("aria-labelledby", label.id);
  }
  const host = document.createElement("div");
  host.className = passwordRevealHost();
  field.classList.add(...passwordRevealField().split(" "));
  field.replaceWith(host);
  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = passwordReveal();
  toggle.dataset.part = "login/password-reveal";
  toggle.dataset.wordsLabel = "screens.gate.showPassword";
  toggle.setAttribute("aria-label", i18next.t("screens.gate.showPassword"));
  host.append(field, toggle);
  showPassword(false);
  // THE FIELD KEEPS THE FOCUS when a pointer presses the button: the press must not take it.
  toggle.addEventListener("mousedown", (event) => event.preventDefault());
  toggle.addEventListener("click", () => {
    const kept = document.activeElement === field;
    const { selectionStart, selectionEnd } = field;
    showPassword(field.type === "password");
    if (!kept) return;
    field.focus();
    field.setSelectionRange(selectionStart, selectionEnd);
    // A CHANGE OF TYPE REBUILDS THE FIELD'S BOX, and the browser resets the caret when it does, after
    // this handler returns: the caret is put back once more, on the frame that follows.
    requestAnimationFrame(() => field.setSelectionRange(selectionStart, selectionEnd));
  });
}

/**
 * Shows or hides what the password field holds, its button drawn to match.
 *
 * @param shown True to show the value as text.
 */
function showPassword(shown: boolean): void {
  const field = node<HTMLInputElement>('#loginform input[name="password"]');
  const toggle = node<HTMLElement>('[data-part="login/password-reveal"]');
  if (field) field.type = shown ? "text" : "password";
  if (!toggle) return;
  toggle.setAttribute("aria-pressed", String(shown));
  toggle.innerHTML = svgIcon(shown ? icons.eyeOff : icons.eye);
}

/**
 * Empties the password form.
 *
 * THE FORM OUTLIVES THE SESSION IT OPENS: only hidden, it offered the e-mail and the password typed in it to whoever
 * held the device at the next sign-out.
 */
export function emptyForm(): void {
  node<HTMLFormElement>("#loginform")?.reset();
}

/**
 * Opens or closes the password form behind its disclosure.
 *
 * @param open True to show the form.
 */
export function setPasswordOpen(open: boolean): void {
  const form = node("#loginform");
  const disclosure = node('[data-part="login/password-disclosure"]');
  if (form) form.hidden = !open;
  // A FORM CLOSED HIDES WHAT WAS TYPED: it never comes back showing it.
  if (!open) showPassword(false);
  disclosure?.setAttribute("aria-expanded", String(open));
}

/** The reason `signOut` gives when v1 never confirmed the end of the session. */
export const SIGN_OUT_UNCONFIRMED = "signout.unconfirmed";
/** The reason said once a sign-out asked again is not confirmed either. */
const SIGN_OUT_STILL = "signout.still";
/** The reason said once a sign-out asked again closed the session. */
export const SIGN_OUT_DONE = "signout.done";

// WHY THE SESSION ENDED, said under the form's subtitle: the closed codes v1 answers a refused session or
// sign-in with, and where each one's words live in `fr.json` (`screens.gate.<key>`). Any other code — an
// unknown e-mail, a wrong password — says nothing here: it must tell nothing (O-K1-4).
const REASONS: Readonly<Record<string, string>> = {
  "auth.required": "reasonExpired",
  "auth.access_disabled": "reasonDisabled",
  "auth.account_deleted": "reasonAccountDeleted",
  "auth.password_reset": "reasonPasswordReset",
  // Not a server code: the interface's own, for a sign-out v1 never confirmed (`entry.ts`).
  [SIGN_OUT_UNCONFIRMED]: "reasonSignOutUnconfirmed",
  [SIGN_OUT_STILL]: "reasonSignOutStill",
  [SIGN_OUT_DONE]: "reasonSignOutDone",
};

/** The reasons that leave the session perhaps open: the sign-out is offered again beside them. */
const UNCONFIRMED: ReadonlySet<string | undefined> = new Set([SIGN_OUT_UNCONFIRMED, SIGN_OUT_STILL]);

/** Asks the server again to end the session; true once it confirmed. Given by the entry, which owns the sign-out. */
let endSession: () => Promise<boolean> = async () => false;

/** The sign-out being asked again, or null. A sign-in waits for it: it would end the session just opened. */
let retrying: Promise<void> | null = null;

/** Draws « Réessayer la déconnexion »: off with its words while it is asked, off while somebody signs in. */
function drawRetry(): void {
  const button = node<HTMLButtonElement>('[data-part="login/signout-retry"]');
  if (!button) return;
  button.disabled = retrying !== null || signingIn || plexAsked;
  worded(button, retrying === null ? "retrySignOut" : "retryingSignOut");
}

/** Asks for the sign-out again, and says what came of it. One at a time. */
function retrySignOut(): void {
  if (retrying !== null || signingIn || plexAsked) return;
  retrying = endSession().then((confirmed) => {
    retrying = null;
    sayReason(confirmed ? SIGN_OUT_DONE : SIGN_OUT_STILL);
  });
  drawRetry();
}

/**
 * Offers the sign-out again under the line that says it was not confirmed, or takes the offer down.
 *
 * @param offered Whether the session may still be open.
 */
function offerRetry(offered: boolean): void {
  let button = node<HTMLButtonElement>('[data-part="login/signout-retry"]');
  if (!button) {
    const gate = node("#login");
    const anchor = node('[data-part="login/plex"]') ?? node("#loginform");
    if (!offered || !gate || !anchor) return;
    button = document.createElement("button");
    button.type = "button";
    // AS WIDE AS THE CARD BELOW IT (`.logincard`), never the page's whole width.
    button.className = `${actionButton({ kind: "cardFoot" })} ${crossReferenceLink()} max-w-[340px]`;
    button.dataset.part = "login/signout-retry";
    button.addEventListener("click", retrySignOut);
    gate.insertBefore(button, anchor);
  }
  button.hidden = !offered;
  drawRetry();
}

/**
 * Says why the session ended, or takes the line down.
 *
 * AT RUN TIME, NOT IN THE MARKUP, for the reason `loginByEmail` gives: the gate is the region the design
 * host extracts byte for byte, and the host's own page says its reason server-side.
 *
 * @param code The refusal code the server gave, if any. A plain visit, or a code that is no reason,
 *     shows no line.
 */
export function sayReason(code: string | undefined): void {
  const key = code === undefined ? undefined : REASONS[code];
  let line = node<HTMLElement>('[data-part="login/reason"]');
  if (key === undefined) {
    if (line) line.hidden = true;
    offerRetry(false);
    return;
  }
  if (!line) {
    // IN THE GATE, BEFORE ITS FIRST DOOR — and not in the password form, which rests CLOSED behind its
    // disclosure while Plex is the way in: a reason said inside it would be said to no one.
    const gate = node("#login");
    const anchor = node('[data-part="login/plex"]') ?? node("#loginform");
    if (!gate || !anchor) return;
    line = document.createElement("p");
    // CENTRED, like the gate's other lines: wrapped on a phone it would read left-aligned under the logo.
    line.className = "loginerr text-center";
    line.dataset.part = "login/reason";
    line.setAttribute("role", "status");
    gate.insertBefore(line, anchor);
  }
  worded(line, key);
  line.hidden = false;
  offerRetry(UNCONFIRMED.has(code));
}

/**
 * Puts the gate in its resting shape: Plex offered, the password closed —
 * or open, when the gate is shown for a refusal the form carries.
 *
 * @param passwordOpen Whether the form is to be shown.
 */
export function restGate(passwordOpen: boolean): void {
  if (!plexBlock()) return;
  stopPlex();
  const unreachable = node('[data-part="login/plex-unreachable"]');
  if (unreachable) unreachable.hidden = true;
  const refusal = node("#loginerr");
  if (refusal) refusal.textContent = i18next.t("screens.gate.invalid");
  // A GATE PUT BACK NEVER SHOWS WHAT WAS TYPED, even when the form comes back open: `setPasswordOpen` hides
  // only on close, and a Plex sign-in can end with the field still revealed.
  showPassword(false);
  setPasswordOpen(passwordOpen);
}

// THE PLEX SIGN-IN IN FLIGHT: its generation, so a wait cancelled or
// superseded stops asking, and the page opened for it, closed once it ends.
let plexGeneration = 0;
let plexPage: Window | null = null;
// WHETHER ONE IS UNDER WAY, from the tap to its ending: it holds the button.
let plexAsked = false;

/**
 * Draws Plex's button: off with its words from the tap until the sign-in ends, as it was otherwise.
 *
 * @param asked Whether a sign-in is under way.
 */
function drawPlexAsked(asked: boolean): void {
  plexAsked = asked;
  const button = node<HTMLButtonElement>('[data-part="login/plex-submit"]');
  if (!button) return;
  button.disabled = asked;
  worded(button, asked ? "plexConnecting" : "plex");
  drawRetry();
}

/** Shows or hides one part of the Plex block. */
function showPart(part: string, shown: boolean): void {
  const found = node(`[data-part="login/${part}"]`);
  if (found) found.hidden = !shown;
}

/** Ends the Plex sign-in in flight: no more asking, no wait, no page left open. */
function stopPlex(): void {
  plexGeneration += 1;
  drawPlexAsked(false);
  showPart("plex-pending", false);
  plexPage?.close();
  plexPage = null;
}

/**
 * Lands the signed-in account where the gate came up, or on its entry page,
 * once its rights are read.
 *
 * A read CANCELLED — the cache cleared under it, by a sign-out or a driven
 * state — lands nowhere and says nothing: whatever cleared it has moved the
 * interface on. Any other failure is left to surface.
 */
async function land(): Promise<void> {
  // SIGNED IN, BY EITHER DOOR: nothing typed at the gate stays behind it.
  emptyForm();
  const client = sharedQueryClient;
  if (client === undefined) return ending();
  // SOMEBODY IS SIGNED IN AGAIN: the interface follows the account this landing reads.
  followTheSignedIn();
  readAgain();
  await client.resetQueries();
  let account: Schemas["Account"];
  try {
    account = await client.fetchQuery({
      queryKey: ACCOUNT_KEY,
      queryFn: async () =>
        (await fetch("/api/v1/auth/me")).json() as Promise<Schemas["Account"]>,
    });
  } catch (failure) {
    if (failure instanceof CancelledError) return;
    throw failure;
  }
  // ANOTHER PERSON STARTS FROM A FRESH DOCUMENT, never in the previous one's: what was typed, ticked, searched or
  // left waiting lives in the memory of every surface, and the only place that empties all of it is a new page.
  // The same account goes on where it was.
  const previous = leaver;
  leaver = undefined;
  if (previous !== undefined && previous !== account.id) {
    forgetPlace();
    await forgetOutbox();
    markSignedIn();
    releaseUnloadGuard();
    location.replace("/");
    return;
  }
  // THE DEVICE GOES WITH THE SESSION just opened: nothing starts again after the gate to send its token.
  installPushRefresh(client);
  const rights = rightsOf(account);
  const place = takePlace(rights);
  if (place) landSignedIn(place.page, place.dials);
  else landSignedIn(entryPageFor(rights));
  ending();
}

/** Says Plex does not answer, and opens the password: the door of last resort. */
function plexDown(): void {
  showPart("plex-unreachable", true);
  setPasswordOpen(true);
}

/**
 * Says a 503 of Plex's door: by its own code when it carries one, else that Plex does not answer.
 *
 * A SERVER THAT IS NOT CONFIGURED IS NOT ONE THAT « DOES NOT ANSWER » (row 741): every 503 read « Plex ne
 * répond pas », whatever the server said of it. The password door opens in every case: it is the way in.
 * plex.tv down (`plex.unreachable`) IS that line, and keeps it.
 *
 * @param answer The 503.
 */
async function plexUnavailable(answer: Response): Promise<void> {
  const body = await bodyOf(answer);
  const code = refusalCodeOf(body);
  if (code === undefined || code === PLEX_DOWN || !i18next.exists(`refusals.${code}`)) return plexDown();
  plexRefused(body);
  setPasswordOpen(true);
}

/**
 * Says why Plex's door refused, in `fr.json`'s words for its code.
 *
 * THE CODE OF A REFUSED SIGN-IN IS BOTH DOORS' and its words speak of a password: nobody typed one here.
 *
 * @param body The problem the server answered.
 */
function plexRefused(body: unknown): void {
  const refusal = node('[data-part="login/plex-refusal"]');
  if (!refusal) return;
  refusal.textContent = refusalCodeOf(body) === REFUSED ? i18next.t("screens.gate.plexRefused")
    : refusalWords(body, "screens.gate.invalid");
  refusal.hidden = false;
}

/** The answer's body, or nothing when it carries none. */
async function bodyOf(answer: Response): Promise<unknown> {
  return answer.json().catch(() => undefined);
}

/**
 * Starts a Plex sign-in: a PIN from the server, Plex's page opened, then the
 * PIN asked about until it is claimed, refused or expired.
 *
 * THE PAGE IS OPENED IN THE TAP, before the server answers: a window opened
 * after an `await` is a popup the browser blocks. Its address follows.
 *
 * ONE AT A TIME, SAID AT THE TAP: the button showed nothing while the server was slow, and each further tap
 * asked another PIN and opened another page. « Annuler », under the wait, is the way out.
 */
async function signInWithPlex(): Promise<void> {
  if (plexAsked) return;
  stopPlex();
  const generation = plexGeneration;
  drawPlexAsked(true);
  showPart("plex-unreachable", false);
  showPart("plex-refusal", false);
  plexPage = window.open("", "_blank");
  if (retrying !== null) await retrying;
  if (generation !== plexGeneration) return;
  const started = await fetch("/api/v1/auth/plex/start", {
    method: "POST",
  }).catch(() => null);
  if (generation !== plexGeneration) return;
  if (started === null) return (stopPlex(), plexDown());
  if (started.status === UNREACHABLE) return (stopPlex(), plexUnavailable(started));
  const body = await bodyOf(started);
  if (!started.ok) return (stopPlex(), plexRefused(body));
  const { pinId, signInUrl } = body as Schemas["StartedPlexSignIn"];
  if (plexPage) plexPage.location.href = signInUrl;
  node<HTMLAnchorElement>('[data-part="login/plex-reopen"]')?.setAttribute(
    "href",
    signInUrl,
  );
  await awaitPlex(pinId, generation);
}

/**
 * Asks about one PIN once a second while it is unclaimed, its wait drawn.
 *
 * @param pinId The PIN `startPlexSignIn` answered.
 * @param generation The sign-in this wait belongs to.
 */
async function awaitPlex(pinId: number, generation: number): Promise<void> {
  while (generation === plexGeneration) {
    const answer = await postJson("/api/v1/auth/plex", { pinId }).catch(() => null);
    if (generation !== plexGeneration) return;
    if (answer?.status === PENDING) {
      showPart("plex-pending", true);
      await new Promise((done) => setTimeout(done, POLL_EVERY));
      // A GATE NO LONGER SHOWN ASKS NOTHING MORE: whatever lifted it has moved
      // the interface on, and a claim landing now would sign in under it.
      if (node<HTMLElement>("#login")?.hidden !== false) return stopPlex();
      continue;
    }
    stopPlex();
    if (answer?.ok) {
      // THE BUTTON STAYS BUSY while the account is read and the frame lands, then is given back under the gate.
      drawPlexAsked(true);
      try {
        return await land();
      } finally {
        drawPlexAsked(false);
      }
    }
    if (answer === null) return plexDown();
    if (answer.status === UNREACHABLE) return plexUnavailable(answer);
    return plexRefused(await bodyOf(answer));
  }
}

/** Whether a password sign-in is asked and not answered yet. */
let signingIn = false;

/** Draws the password door's button: off with its words while the sign-in is asked, as it was otherwise. */
function drawSubmit(): void {
  drawRetry();
  const button = node<HTMLButtonElement>('[data-part="login/submit"]');
  if (!button) return;
  button.disabled = signingIn;
  button.textContent = i18next.t(signingIn ? "screens.gate.signingIn" : "screens.gate.submit");
}

/**
 * Signs in with a password — the owner's fallback, or a local account's door.
 *
 * @param email The account's e-mail, as typed.
 * @param password The password typed.
 */
async function signInWithPassword(
  email: string,
  password: string,
): Promise<void> {
  const refusal = node("#loginerr");
  // ASKED, AND SAID ASKED: the button is off with « Connexion… » from the submit to the answer. It kept « Se
  // connecter », so a slow answer read as a press not taken, and each further press sent the credentials again.
  if (signingIn) return;
  signingIn = true;
  drawSubmit();
  if (retrying !== null) await retrying;
  const answer = await postJson("/api/v1/auth/login", { email, password }).catch(() => null);
  if (answer?.ok) {
    // THE BUTTON STAYS BUSY while the account is read and the frame lands, then is given back under the gate.
    try {
      return await land();
    } finally {
      signingIn = false;
      drawSubmit();
    }
  }
  signingIn = false;
  drawSubmit();
  if (refusal) {
    // THE LINE IS AN ALERT, so a screen reader says the refusal it cannot see appear.
    refusal.setAttribute("role", "alert");
    // A REQUEST NEVER ANSWERED IS NOT « BAD CREDENTIALS »: nothing was checked, and the line says so. NOR IS A
    // SERVER ERROR WITH NO CODED BODY (row 666): a proxy's 502 while the service restarts checked nothing either.
    const body = answer === null ? undefined : await bodyOf(answer);
    const unchecked = answer === null || (answer.status >= SERVER_ERROR && refusalCodeOf(body) === undefined);
    refusal.textContent = unchecked
      ? i18next.t("screens.gate.noAnswer")
      : refusalWords(body, "screens.gate.invalid");
    refusal.hidden = false;
  }
}

/**
 * Installs the gate's two doors.
 *
 * @param end What follows a sign-in: the gate lifted and the wait covered.
 * @param signOutAgain Asks the server again to end a session whose end it did not confirm; true once it did.
 */
export function installGate(end: Ending, signOutAgain = endSession): void {
  ending = end;
  endSession = signOutAgain;
  document.querySelector("#loginform")?.addEventListener("submit", (event) => {
    event.preventDefault();
    const fields = new FormData(event.currentTarget as HTMLFormElement);
    // THE FIELD KEEPS ITS NAME `username`: it is the host's region (R427), and
    // the name is what a password manager files the e-mail under.
    const email = String(fields.get("username") ?? "").trim();
    const password = String(fields.get("password") ?? "");
    // WHATEVER BECOMES OF THE SUBMIT, the secret is hidden again.
    showPassword(false);
    // An empty field shows the refusal state and asks nobody.
    if (!email || !password) {
      const refusal = node("#loginerr");
      if (refusal) refusal.hidden = false;
      return;
    }
    void signInWithPassword(email, password);
  });
}
