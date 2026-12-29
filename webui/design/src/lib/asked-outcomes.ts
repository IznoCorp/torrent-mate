// The outcomes a person asked for on this device and was not told yet: a Plex check, a relaunch, a rescrape, a search, an
// act that waits its turn.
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

/** One run asked for, kept by its uid: a medium's rescrape, a follow's search. */
export type AskedRun = Asked & { kind: "rescrape" | "search" };

/** One act that waits its turn, kept by its uid. */
export type AskedAct = Asked & { kind: "act" };

/** One outcome owed. */
export type AskedOutcome = AskedCheck | AskedRelaunch | AskedRun | AskedAct;

/** Where they are kept: the name dates from the Plex checks alone. */
const STORAGE_KEY = "tm-asked-plex-checks";

/** Past this age, in seconds, an outcome is news no more. */
const FORGOTTEN_AFTER_S = 86_400;

/** What a page that may not store anything keeps: its own, for its own life. */
let here: Record<string, AskedOutcome> = {};

/**
 * The outcomes owed, by what they are kept under: a journey, a run, an act.
 *
 * @returns Them.
 */
export function askedOutcomes(): Record<string, AskedOutcome> {
  try {
    const kept = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "{}") as Record<string, AskedOutcome & { asked: number }>;
    const oldest = Date.now() / 1000 - FORGOTTEN_AFTER_S;
    return Object.fromEntries(Object.entries(kept).filter(([, one]) => one.asked > oldest));
  } catch {
    return here;
  }
}

/**
 * Writes the outcomes owed.
 *
 * @param owed Them, by key.
 */
function write(owed: Record<string, AskedOutcome>): void {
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
  const dated: AskedOutcome & { asked: number } = Object.assign({ asked: Date.now() / 1000 }, asked);
  write({ ...askedOutcomes(), [key]: dated });
}

/**
 * Takes one out, now that it is known.
 *
 * @param key The journey, the run or the act.
 * @returns True the first time only: another tab of the application may have said it.
 */
export function takeAsked(key: string): boolean {
  const { [key]: found, ...rest } = askedOutcomes();
  if (found === undefined) return false;
  write(rest);
  return true;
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

/**
 * Says something to a page that is seen, after the outcome said before it has been read: several are owed at once on
 * arrival, and a message takes the place of the one on screen.
 *
 * @param words What to say, worded when it is said; null for nothing any more.
 */
export function sayInTurn(words: () => string | null): void {
  whenSeen(() => {
    const wait = readBy - Date.now();
    // A CLOCK SET BACK holds nothing: no wait is longer than a message.
    if (wait > 0 && wait <= READ_IN_MS) return void setTimeout(() => sayInTurn(words), wait);
    const message = words();
    if (message === null) return;
    readBy = Date.now() + READ_IN_MS;
    toast?.show({ message });
  });
}

/**
 * Says one outcome owed, once.
 *
 * @param key The journey, the run or the act.
 * @param message What to say, worded when it is said.
 */
export function sayAsked(key: string, message: () => string): void {
  sayInTurn(() => takeAsked(key) ? message() : null);
}

/** Forgets them all: they are the account's that asked, and its session is over. */
export function forgetAskedOutcomes(): void {
  readBy = 0;
  write({});
}
