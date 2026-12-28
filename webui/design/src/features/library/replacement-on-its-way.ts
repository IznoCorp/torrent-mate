// A NEW COPY OF WHAT IS BEING DELETED may already be on its way: downloaded, or waiting for its disk.
//
// THE DELETION TAKES WHAT THE LIBRARY HOLDS AND NOTHING ELSE, so a film deleted while its replacement waited for its
// disk came back minutes later, with nothing having said it would (dev, 2026-12-28). The confirmation says it, and
// offers to set the new copy aside in the same act.
import i18next from "i18next";
import { heldRights } from "../../lib/account";
import type { QueueCard } from "../../lib/engine-queue";
import type { MediaRef } from "../../lib/membership";
import { HELD, send, sharedQueryClient } from "../../lib/query-client";
import { sayQueued } from "../../lib/queued-acts";
import { currentQueueQuery, stagedMediaAddress, type AcquisitionQueue } from "../../lib/queue";
import { toast } from "../../lib/shell-doors";
import { neverHeldWords } from "../../lib/unsent-words";
import type { DialogBlock } from "../../ui/dialog/contract";

/** A new copy of a doomed medium. */
export type OnItsWay = {
  /** The medium being deleted. */
  title: string;
  /** Its staged folder; null while it still downloads. */
  mediaId: string | null;
  /** Whether its copy to the disk has begun: it is never cut, and goes to its end. */
  copying: boolean;
};

/** What a deletion names of a medium. */
type Doomed = { title: string; ref: MediaRef; kind?: "movie" | "show" };

/** The rungs from which a release is taken: before them, nothing is on its way yet. */
const TAKEN = ["downloading", "arrived"];

/**
 * Whether a card is a new copy of a medium, on its way to the library.
 *
 * @param card The card.
 * @param doomed The medium.
 * @returns True for a live journey of that medium whose release is taken.
 */
function brings(card: QueueCard, { ref, kind }: Doomed): boolean {
  if (card.closure != null || String(card.ids?.[ref.provider] ?? "") !== ref.providerId) return false;
  // A FILM AND A SHOW CAN SHARE A NUMBER: a side that does not know its kind matches either.
  if (kind !== undefined && card.kind !== null && card.kind !== kind) return false;
  return card.mediaId !== null
    || (card.ladder ?? []).some((rung) => TAKEN.includes(rung.rung) && (rung.state === "now" || rung.state === "done"));
}

/**
 * The new copies of doomed media on their way, read fresh.
 *
 * A READ THAT FAILS NAMES NONE: an account that may not read the queue is refused each time, and the deletion it
 * confirms is the same.
 *
 * @param doomed The media a deletion names.
 * @returns Them.
 */
export async function readOnTheirWay(doomed: readonly Doomed[]): Promise<OnItsWay[]> {
  let queue: AcquisitionQueue | undefined;
  try {
    queue = await sharedQueryClient?.fetchQuery({ ...currentQueueQuery(), staleTime: 0 });
  } catch {
    return [];
  }
  const cards = [...(queue?.arrivals ?? []), ...(queue?.inFlight ?? []), ...(queue?.blocked ?? [])];
  const found = doomed.flatMap((one) => cards.filter((card) => brings(card, one)).map((card): OnItsWay => {
    const filing = (card.ladder ?? []).find((rung) => rung.filing != null)?.filing;
    return { title: one.title, mediaId: card.mediaId, copying: filing != null && filing.state !== "waiting" };
  }));
  // ONE FOLDER IS SAID ONCE, whichever lists carry its card.
  return found.filter((one, at) => one.mediaId === null || found.findIndex((other) => other.mediaId === one.mediaId) === at);
}

/** Those the reader may set aside: a staged folder whose copy has not begun, for an account that holds the pipeline. */
export function settable(ways: readonly OnItsWay[]): OnItsWay[] {
  return heldRights().holds("pipeline.control") ? ways.filter((one) => one.mediaId !== null && !one.copying) : [];
}

/**
 * What the confirmation says of them, and the choice it carries.
 *
 * @param ways The new copies.
 * @param toggle Told whether they are to be set aside.
 * @returns The blocks; none when nothing is on its way.
 */
export function onTheirWayBlocks(ways: readonly OnItsWay[], toggle: (checked: boolean) => void): DialogBlock[] {
  const say = (key: string, options?: Record<string, string | number>) => i18next.t(`verbs.library.delete.onItsWay.${key}`, options);
  const titles = [...new Set(ways.map((one) => one.title))];
  if (titles.length === 0) return [];
  const offered = settable(ways);
  const copying = ways.some((one) => one.copying);
  return [
    {
      type: "warning",
      strong: say("lead", { count: titles.length, title: titles[0] }),
      text: say(copying ? "copying" : "text"),
    },
    ...(offered.length === 0 ? [] : [{ type: "check" as const, label: say("choice", { count: offered.length }), checked: false, toggle }]),
  ];
}

/**
 * Sets the new copies aside, before anything of the library goes.
 *
 * ONE THAT IS REFUSED STOPS THE ACT: the reader asked for both, and a deletion alone would give the film back.
 *
 * @param ways Them.
 * @returns What to say after the deletion's own words, or null when one could not be set aside: said, and nothing
 *   is to be deleted.
 */
export async function setAsideFirst(ways: readonly OnItsWay[]): Promise<string | null> {
  let waits = false;
  for (const one of ways) {
    if (one.mediaId === null) continue;
    try {
      const answer = await send<{ act?: unknown }>("POST", stagedMediaAddress(one.mediaId, "discard"));
      const act = answer !== HELD && typeof answer?.act === "string" ? answer.act : null;
      if (act !== null) {
        waits = true;
        sayQueued("discard_staged", one.title, act);
      }
    } catch (failure) {
      const why = neverHeldWords(failure, "verbs.library.delete.onItsWay.refused");
      toast?.show({ message: i18next.t("verbs.library.delete.onItsWay.nothingDeleted", { why }) });
      return null;
    } finally {
      for (const queryKey of [["/api/v1/acquisition/to-handle"], ["/api/v1/staging/media"]])
        void sharedQueryClient?.invalidateQueries({ queryKey });
    }
  }
  return i18next.t(`verbs.library.delete.onItsWay.${waits ? "asideQueued" : "aside"}`);
}
