// The outcomes a person asked for on this device and was not told yet: a Plex check, a relaunch, a rescrape, a search, an
// act that waits its turn, a maintenance command, a cross-seed, the service's restart.
//
// ON THE DEVICE, because each outlives the page: it lasts up to a quarter of an hour and more, and the page is reloaded or
// the application killed meanwhile. The card says that something is under way; it does not say that a person asked for
// it here, and every filing goes the same way with nobody waiting to hear of it.

import { isRequestFailure } from "./query-client";
import { toast } from "./shell-doors";
import { whenSeen } from "./when-seen";

/** What each carries. */
type Asked = {
  /** The medium, where nothing served names it any more. */
  title: string;
};

/** What one that ends on a journey's card carries: the instant, epoch seconds, a block must be dated after to be its answer. */
type AskedOfJourney = Asked & { after: number };

/** Where a card stood when it was relaunched. */
export type StoppedAs = { rung: string; reason?: string; failedStep?: string };

/** One Plex check asked for: what was kept before relaunches were says no kind. */
export type AskedCheck = AskedOfJourney & { kind?: "plex" };

/** One relaunch asked for. */
export type AskedRelaunch = AskedOfJourney & { kind: "relaunch"; was?: StoppedAs };

/** One release set aside for another, whose search is asked once its files are gone. */
export type AskedReplacement = AskedOfJourney & { kind: "replace"; was?: StoppedAs };

/** One run asked for, kept by its uid: a medium's rescrape, a follow's search, the taking of a release picked. */
export type AskedRun = Asked & { kind: "rescrape" | "search" | "pick" };

/** One maintenance command asked for, kept by its run's uid, its title the command's id: blank, it changed nothing. */
export type AskedCommand = Asked & { kind: "maintenance"; dry: boolean };

/** One cross-seed asked for, searched or published: the origin's hash and the trackers asked about. */
export type AskedCrossSeed = Asked & { kind: "cross-seed"; infoHash: string; trackers: string[] };

/** The service's restart, asked for once at a time: the instant it was, epoch milliseconds. */
export type AskedRestart = Asked & { kind: "restart"; at: number };

/**
 * One provisional password asked for, kept by its account, its title the account's name: never the password. `left` once
 * its page was left before the answer.
 */
export type AskedPassword = Asked & { kind: "password"; left?: true };

/** One act that waits its turn, kept by its uid. */
export type AskedAct = Asked & { kind: "act" };

/** One outcome owed. */
export type AskedOutcome =
  | AskedCheck | AskedRelaunch | AskedReplacement | AskedRun | AskedAct | AskedCommand | AskedCrossSeed | AskedRestart
  | AskedPassword;

/** One as it is kept: when it was asked for, and whether it was said since. */
type Kept = AskedOutcome & { asked: number; told?: true };

/** Where they are kept: the name dates from the Plex checks alone. */
const STORAGE_KEY = "tm-asked-plex-checks";

/** Past this age, in seconds, an outcome is news no more. */
const FORGOTTEN_AFTER_S = 86_400;

/** What a page that may not store anything keeps: its own, for its own life. */
let here: Record<string, Kept> = {};

/**
 * What was asked for on this device in the last day, said or not.
 *
 * @returns Them, by key.
 */
function kept(): Record<string, Kept> {
  try {
    const kept = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "{}") as Record<string, Kept>;
    const oldest = Date.now() / 1000 - FORGOTTEN_AFTER_S;
    return Object.fromEntries(Object.entries(kept).filter(([, one]) => one.asked > oldest));
  } catch {
    return here;
  }
}

/**
 * The outcomes owed, by what they are kept under: a journey, a run, an act.
 *
 * @returns Them.
 */
export function askedOutcomes(): Record<string, AskedOutcome> {
  return Object.fromEntries(Object.entries(kept()).filter(([, one]) => !one.told));
}

/**
 * Whether one was asked for on this device, a tab having said it since or not.
 *
 * @param key The journey, the run or the act.
 * @returns True for a day.
 */
export function askedHere(key: string): boolean {
  return kept()[key] !== undefined;
}

/**
 * Writes what was asked for.
 *
 * @param owed Them, by key.
 */
function write(owed: Record<string, Kept>): void {
  here = owed;
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(owed));
  } catch {
    // no storage: `here` keeps them for the life of the page
  }
}

/**
 * Keeps one until it is said, in place of an earlier one of the same key.
 *
 * @param key The journey, the run or the act.
 * @param asked What was asked.
 */
export function keepAsked(key: string, asked: AskedOutcome): void {
  const dated: Kept = Object.assign({ asked: Date.now() / 1000 }, asked);
  write({ ...kept(), [key]: dated });
}

/**
 * Takes one out, now that it is known. That it was asked for here stays known: another tab may learn of its end later.
 *
 * @param key The journey, the run or the act.
 * @returns True the first time only: another tab of the application may have said it.
 */
export function takeAsked(key: string): boolean {
  const all = kept();
  const found = all[key];
  if (found === undefined || found.told) return false;
  write({ ...all, [key]: { ...found, told: true } });
  return true;
}

/** What is known at once, or once the other tabs have been asked. */
type Later<T> = T | Promise<T>;

/** How long a claim is held, in milliseconds: until what was taken out is read so by every tab. */
const CLAIM_HELD_MS = 2_000;

/**
 * Takes some out, each by one tab alone.
 *
 * TWO TABS LEARN OF ONE END AT THE SAME INSTANT, from the same event, and what one writes on the device reaches the
 * other a moment later: both found it owed, and both said it. The browser gives a lock to one of them.
 *
 * @param keys The journeys, the runs or the acts.
 * @param words What to say of those this tab took.
 * @returns The words: at once in a browser that has no locks.
 */
export function claimAsked(keys: readonly string[], words: (taken: readonly string[]) => string | null): Later<string | null> {
  const locks = (globalThis.navigator as Navigator | undefined)?.locks as LockManager | undefined;
  if (locks === undefined) return words(keys.filter(takeAsked));
  const claims = keys.map((key) => new Promise<boolean>((claimed) => {
    locks.request(`tm-asked:${key}`, { ifAvailable: true }, (lock) => {
      const taken = lock !== null && takeAsked(key);
      claimed(taken);
      return taken ? new Promise((read) => setTimeout(read, CLAIM_HELD_MS)) : undefined;
    }).catch(() => claimed(takeAsked(key)));
  }));
  return Promise.all(claims).then((taken) => words(keys.filter((_, index) => taken[index])));
}

/** The answers that say nothing of the run asked about: the session is gone, or the ask came too late or too often. */
const NOT_ABOUT_THE_RUN: readonly number[] = [401, 408, 429];

/**
 * Whether a read's failure says the outcome will never be read: no right to it, or nothing under that name.
 *
 * @param failure What the read threw.
 * @returns True for such a refusal; false for a session gone, or no answer at all: it stays owed.
 */
export function neverRead(failure: unknown): boolean {
  return isRequestFailure(failure) && failure.status < 500 && !NOT_ABOUT_THE_RUN.includes(failure.status);
}

/** How long one outcome is left on screen before the next takes its place: a message's own life. */
const READ_IN_MS = 5_000;

/** The instant, epoch milliseconds, the last outcome said has been read by. */
let readBy = 0;

/** The outcome being claimed from the other tabs, if one is: the next waits for it. */
let claiming: Promise<void> | null = null;

/**
 * Says something to a page that is seen, after the outcome said before it has been read: several are owed at once on
 * arrival, and a message takes the place of the one on screen.
 *
 * @param words What to say, worded when it is said; null for nothing any more.
 */
export function sayInTurn(words: () => Later<string | null>): void {
  whenSeen(() => {
    if (claiming !== null) return void claiming.then(() => sayInTurn(words));
    const wait = readBy - Date.now();
    // A CLOCK SET BACK holds nothing: no wait is longer than a message.
    if (wait > 0 && wait <= READ_IN_MS) return void setTimeout(() => sayInTurn(words), wait);
    const message = words();
    if (!(message instanceof Promise)) return show(message);
    claiming = message.then(show).finally(() => (claiming = null));
  });
}

/**
 * Shows an outcome, and leaves it the time to be read.
 *
 * @param message It; null for nothing to say.
 */
function show(message: string | null): void {
  if (message === null) return;
  readBy = Date.now() + READ_IN_MS;
  toast?.show({ message });
}

/**
 * Says one outcome owed, once.
 *
 * @param key The journey, the run or the act.
 * @param message What to say, worded when it is said.
 */
export function sayAsked(key: string, message: () => string): void {
  sayInTurn(() => claimAsked([key], (taken) => taken.length > 0 ? message() : null));
}

/** Forgets them all: they are the account's that asked, and its session is over. */
export function forgetAskedOutcomes(): void {
  readBy = 0;
  write({});
}
