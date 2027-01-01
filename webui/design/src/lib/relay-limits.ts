// How long a connection is given, and on what schedule it is tried again.
//
// ITS OWN SUBJECT: `relay.ts` holds a socket and decides what to do with it;
// this holds the numbers that decision is made against, and the two reasons
// each number is what it is. Nothing here touches a socket.

// A RESTART IS WAITED OUT AT ONE CALL A SECOND: the server is back within seconds, and a ladder that had climbed to
// 4 s and 8 s brought an open page back up to 4 s after it. The first call is sooner, a dropped link on a server
// that answers comes back at once. A server still away after 20 s is not restarting: the calls then draw apart.
// It is a RECONNECTION SCHEDULE and not a poll: it stops the moment a connection succeeds.
const FIRST_MILLISECONDS = 250;
const NEAR_MILLISECONDS = 1000;
const NEAR_FOR_MILLISECONDS = 20_000;
// Then how long each further delay is used, and the longest of all.
const FAR_STEPS = [{ until: 30_000, delay: 2000 }, { until: 60_000, delay: 4000 }] as const;
const FARTHEST_MILLISECONDS = 8000;

// HOW MUCH OF A DELAY IS LEFT TO CHANCE. Every open page loses the server at the same instant, and without it they
// all call in the same one, every time. Taken off the delay, never added: the delays above stay the longest.
const CHANCE = 0.25;

// How many attempts may fail before the interface stops saying « reconnecting »
// and starts saying « this screen is not updating ». Past this point the sum of
// the delays above is several seconds, which is longer than a reader will read
// a stale list without being told.
const ATTEMPTS_BEFORE_LOST = 3;

// HOW LONG SILENCE MAY LAST BEFORE THE LINK IS PRESUMED DEAD, and this is the
// defect the whole lot turned on. A socket can go HALF-OPEN — the laptop
// sleeps, the phone backgrounds the application, a proxy drops an idle flow —
// and neither peer receives a FIN. `readyState` stays OPEN, no `close` ever
// arrives, and a client that only listens for `close` believes it is connected
// for as long as the tab lives. With `staleTime: Infinity` underneath there is
// no clock to correct it: every screen freezes at the instant of the drop while
// the interface says « Connecté ». That is §8 exactly inverted, inside the
// feature written to end it.
//
// The server pings after thirty seconds of client silence, so forty-five
// seconds without a frame OF ANY KIND — event, hello or ping — means the link
// is gone. The number is production's, which has answered for this protocol
// against real sockets.
const SILENCE_LIMIT_MILLISECONDS = 45_000;

// HOW LONG AN OPENING MAY TAKE. A hung 101 upgrade — a captive portal, a VPN
// drop, a wedged worker — fires neither `open` nor `close`, so the backoff
// ladder never advances: it only steps on a `close`. Without this the relay
// waits on the browser's own connect timeout, which is minutes on desktop and
// effectively never on some mobile stacks, and the interface sits on
// « Connexion… » with no notice drawn for it.
const OPENING_LIMIT_MILLISECONDS = 10_000;

/**
 * How long to wait before the next attempt.
 *
 * @param attempts How many have failed since the last success.
 * @param awayFor How long ago the first of them was, in milliseconds.
 * @returns The delay, in milliseconds.
 */
export function backoffFor(attempts: number, awayFor: number): number {
  const delay = attempts === 1 ? FIRST_MILLISECONDS
    : awayFor < NEAR_FOR_MILLISECONDS ? NEAR_MILLISECONDS
      : FAR_STEPS.find((step) => awayFor < step.until)?.delay ?? FARTHEST_MILLISECONDS;
  return delay * (1 - CHANCE * Math.random());
}

/**
 * How long a page that stopped calling waits once it may call again.
 *
 * @returns The delay, in milliseconds: every page of a device hears it come back at the same instant.
 */
export const returnDelay = (): number => FIRST_MILLISECONDS * Math.random();

/**
 * Whether the interface should stop saying « reconnecting ».
 *
 * @param attempts How many have failed since the last success.
 * @returns True once the reader should be told the screen is cold.
 */
export function isLost(attempts: number): boolean {
  return attempts > ATTEMPTS_BEFORE_LOST;
}

/** The deadline a socket that has not spoken yet is held to. */
export const openingDeadline = (): number => OPENING_LIMIT_MILLISECONDS;
/** The deadline a socket that has spoken is held to. */
export const silenceDeadline = (): number => SILENCE_LIMIT_MILLISECONDS;
