// The Plex checks a person asked for on this device whose outcome was not said yet.
//
// ON THE DEVICE, because the check outlives the page: it lasts up to a quarter of an hour, and the page is reloaded or
// the application killed meanwhile. The card says that a check is under way; it does not say that a person asked for
// it here, and every filing has one of its own that nobody waits to hear of.

/** One check asked for. */
export type AskedCheck = {
  /** The instant, epoch seconds, a block must be dated after to be its answer. */
  after: number;
  /** The medium, where no card names it any more. */
  title: string;
};

/** Where they are kept. */
const STORAGE_KEY = "tm-asked-plex-checks";

/** Past this age, in seconds, a check is news no more. */
const FORGOTTEN_AFTER_S = 86_400;

/** What a page that may not store anything keeps: its own checks, for its own life. */
let here: Record<string, AskedCheck> = {};

/**
 * The checks whose outcome is owed, by journey.
 *
 * @returns Them.
 */
export function askedChecks(): Record<string, AskedCheck> {
  try {
    const kept = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "{}") as Record<string, AskedCheck & { asked: number }>;
    const oldest = Date.now() / 1000 - FORGOTTEN_AFTER_S;
    return Object.fromEntries(Object.entries(kept).filter(([, check]) => check.asked > oldest));
  } catch {
    return here;
  }
}

/**
 * Writes the checks whose outcome is owed.
 *
 * @param checks Them, by journey.
 */
function write(checks: Record<string, AskedCheck>): void {
  here = checks;
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(checks));
  } catch {
    // no storage: `here` keeps them for the life of the page
  }
}

/**
 * Keeps one check until its outcome is said.
 *
 * @param journeyId The journey's key.
 * @param check The check.
 */
export function keepAskedCheck(journeyId: string, check: AskedCheck): void {
  write({ ...askedChecks(), [journeyId]: { ...check, asked: Date.now() / 1000 } as AskedCheck });
}

/**
 * Takes one check out, its outcome known.
 *
 * @param journeyId The journey's key.
 * @returns True the first time only: another tab of the application may have said it.
 */
export function takeAskedCheck(journeyId: string): boolean {
  const { [journeyId]: found, ...rest } = askedChecks();
  if (found === undefined) return false;
  write(rest);
  return true;
}

/** Forgets them all: they are the account's that asked, and its session is over. */
export function forgetAskedChecks(): void {
  write({});
}
