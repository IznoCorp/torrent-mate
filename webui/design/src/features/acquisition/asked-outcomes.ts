// The outcomes a person asked for on this device and was not told yet: a Plex check, a relaunch.
//
// ON THE DEVICE, because each outlives the page: it lasts up to a quarter of an hour and more, and the page is reloaded or
// the application killed meanwhile. The card says that something is under way; it does not say that a person asked for
// it here, and every filing goes the same way with nobody waiting to hear of it.

import { toast } from "../../lib/shell-doors";
import { whenSeen } from "../../lib/when-seen";

/** What both carry. */
type Asked = {
  /** The instant, epoch seconds, a block must be dated after to be its answer. */
  after: number;
  /** The medium, where no card names it any more. */
  title: string;
};

/** Where a card stood when it was relaunched. */
export type StoppedAs = { rung: string; reason?: string; failedStep?: string };

/** One Plex check asked for: what was kept before relaunches were says no kind. */
export type AskedCheck = Asked & { kind?: "plex" };

/** One relaunch asked for. */
export type AskedRelaunch = Asked & { kind: "relaunch"; was?: StoppedAs };

/** One outcome owed. */
export type AskedOutcome = AskedCheck | AskedRelaunch;

/** Where they are kept: the name dates from the Plex checks alone. */
const STORAGE_KEY = "tm-asked-plex-checks";

/** Past this age, in seconds, an outcome is news no more. */
const FORGOTTEN_AFTER_S = 86_400;

/** What a page that may not store anything keeps: its own, for its own life. */
let here: Record<string, AskedOutcome> = {};

/**
 * The outcomes owed, by journey.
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
 * @param owed Them, by journey.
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
 * Keeps one until it is said, in place of an earlier one of the same journey.
 *
 * @param journeyId The journey's key.
 * @param asked What was asked.
 */
export function keepAsked(journeyId: string, asked: AskedOutcome): void {
  const dated: AskedOutcome & { asked: number } = Object.assign({ asked: Date.now() / 1000 }, asked);
  write({ ...askedOutcomes(), [journeyId]: dated });
}

/**
 * Takes one out, now that it is known.
 *
 * @param journeyId The journey's key.
 * @returns True the first time only: another tab of the application may have said it.
 */
export function takeAsked(journeyId: string): boolean {
  const { [journeyId]: found, ...rest } = askedOutcomes();
  if (found === undefined) return false;
  write(rest);
  return true;
}

/** How long one outcome is left on screen before the next takes its place: a message's own life. */
const READ_IN_MS = 5_000;

/** The instant, epoch milliseconds, the last outcome said has been read by. */
let readBy = 0;

/**
 * Says one outcome owed: to a page that is seen, once, and after the one before it has been read. Several are owed at
 * once on arrival, and a message takes the place of the one on screen.
 *
 * @param journeyId The journey's key.
 * @param message What to say, worded when it is said.
 */
export function sayAsked(journeyId: string, message: () => string): void {
  whenSeen(() => {
    const wait = readBy - Date.now();
    // A CLOCK SET BACK holds nothing: no wait is longer than a message.
    if (wait > 0 && wait <= READ_IN_MS) return void setTimeout(() => sayAsked(journeyId, message), wait);
    if (!takeAsked(journeyId)) return;
    readBy = Date.now() + READ_IN_MS;
    toast?.show({ message: message() });
  });
}

/** Forgets them all: they are the account's that asked, and its session is over. */
export function forgetAskedOutcomes(): void {
  readBy = 0;
  write({});
}
