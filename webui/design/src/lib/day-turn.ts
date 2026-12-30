// What a screen left open past midnight draws again.
//
// A page says « aujourd'hui », « hier », « diffusé le » and counts what is out against the day it is read, and the
// server answers some of its reads by the day too. Nothing told an open page that the day had turned: every read is
// kept for ever, and no event says midnight. It stayed on the day before until the page was loaded again.
//
// TWO DAYS ARE FOLLOWED, the reader's own, which `lib/clock.ts` compares its dates with, and Paris's, which the server
// answers by. They are one day for a reader in France.
//
// LOOKED AT EACH QUARTER OF AN HOUR, and on the return to the page: every zone's midnight falls on one, a change of
// the clocks moves none, and a phone asleep at midnight runs no timer.
import type { QueryClient } from "@tanstack/react-query";
import { useSyncExternalStore } from "react";

import { isWithoutEvents } from "./live-exemptions";

const QUARTER_MS = 900_000;

/** How long past the quarter it is looked at: a server a little behind would still answer by the day before. */
const PAST_MS = 5_000;

/** The part of a document this listens to. */
type Page = Pick<Document, "visibilityState" | "addEventListener" | "removeEventListener">;

const serverDay = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Paris" });

/**
 * The days an instant falls on, the reader's and Paris's.
 *
 * @returns Both, as one text that changes when either turns.
 */
function daysNow(): string {
  const now = new Date();
  return `${now.toDateString()} ${serverDay.format(now)}`;
}

let drawn = daysNow();
const listeners = new Set<() => void>();

const follow = (listener: () => void): (() => void) => {
  listeners.add(listener);
  return () => void listeners.delete(listener);
};

/** The day the page is drawn for: a component that reads it is drawn again, and all it holds, when the day turns. */
export function useDay(): string {
  return useSyncExternalStore(follow, () => drawn, () => drawn);
}

/**
 * Draws again, and reads again, what depends on the day when the day turns.
 *
 * @param client The cache the surfaces read.
 * @param page The document whose return is followed.
 * @returns What stops it.
 */
export function installDayTurn(client: QueryClient, page: Page): () => void {
  let timer: ReturnType<typeof setTimeout>;
  drawn = daysNow();
  const look = (): void => {
    clearTimeout(timer);
    timer = setTimeout(look, QUARTER_MS - ((Date.now() - PAST_MS) % QUARTER_MS));
    const days = daysNow();
    if (days === drawn) return;
    drawn = days;
    for (const listener of [...listeners]) listener();
    // A read already under way is left to land: the return after an absence has just asked them all. Nor is one
    // nothing refreshes by itself: a deletion's list is never swapped under its confirmation.
    void client.invalidateQueries({ predicate: ({ queryKey }) => !isWithoutEvents(queryKey) }, { cancelRefetch: false });
  };
  const returned = (): void => {
    if (page.visibilityState === "visible") look();
  };
  look();
  page.addEventListener("visibilitychange", returned);
  return () => {
    clearTimeout(timer);
    page.removeEventListener("visibilitychange", returned);
  };
}
