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
import { dialog, toast } from "../../lib/shell-doors";
import { listed, readStagedFolder, removalMedium, type StagedFolder } from "../../lib/staged-removal";
import { isDeletionRefused, neverHeldWords } from "../../lib/unsent-words";
import type { DialogBlock } from "../../ui/dialog/contract";
import { QUARANTINE_KEY, QUEUE_KEY, STAGING_KEY } from "../../lib/query-keys";

/** A new copy of a doomed medium. */
export type OnItsWay = {
  /** The key of the doomed medium it brings back. */
  of: string;
  /** The medium being deleted. */
  title: string;
  /** Its staged folder; null while it still downloads. */
  mediaId: string | null;
  /** Whether its copy to the disk has begun: it is never cut, and goes to its end. */
  copying: boolean;
  /** The videos its folder holds, read for a copy that could be set aside; null where they cannot be shown whole. */
  videos: StagedFolder["videos"];
  /** Every journey that uses that folder: the seasons of a show share one, and the act ends them all. */
  journeys: string[] | null;
};

/** What a deletion names of a medium. */
type Doomed = { title: string; ref: MediaRef; kind?: "movie" | "show" };

/** The rungs from which a release is taken: before them, nothing is on its way yet. */
const TAKEN = ["downloading", "arrived"];

/** The rung of a medium put in the library. */
const FILED = "shelved";

/**
 * Whether a card is a new copy of a medium, on its way to the library.
 *
 * @param card The card.
 * @param doomed The medium.
 * @returns True for a live journey of that medium whose release is taken and not filed yet.
 */
function brings(card: QueueCard, { ref, kind }: Doomed): boolean {
  // FILED, IT IS WHAT THE DELETION TAKES: it stays in flight until Plex shows it, and nothing more is coming.
  if ((card.ladder ?? []).some((rung) => rung.rung === FILED && rung.state === "done")) return false;
  if (card.closure != null || String(card.ids?.[ref.provider] ?? "") !== ref.providerId) return false;
  // A FILM AND A SHOW CAN SHARE A NUMBER: a side that does not know its kind matches either.
  if (kind !== undefined && card.kind !== null && card.kind !== kind) return false;
  return removalMedium(card) !== null
    || (card.ladder ?? []).some((rung) => TAKEN.includes(rung.rung) && (rung.state === "now" || rung.state === "done"));
}

/**
 * The new copies of doomed media on their way, read fresh.
 *
 * A READ THAT FAILS IS NOT « NONE »: the film may come back all the same, so the confirmation says it is not known.
 *
 * @param doomed The media a deletion names.
 * @returns Them; null when the queue could not be read.
 */
export async function readOnTheirWay(doomed: readonly Doomed[]): Promise<OnItsWay[] | null> {
  let queue: AcquisitionQueue | undefined;
  try {
    queue = await sharedQueryClient?.fetchQuery({ ...currentQueueQuery(), staleTime: 0 });
  } catch {
    return null;
  }
  if (queue === undefined) return null;
  const cards = [...(queue.arrivals ?? []), ...(queue.inFlight ?? []), ...(queue.blocked ?? [])];
  const found = doomed.flatMap((one) => cards.filter((card) => brings(card, one)).map((card): OnItsWay => {
    const filing = (card.ladder ?? []).find((rung) => rung.filing != null)?.filing;
    return {
      title: one.title, of: `${one.ref.provider}:${one.ref.providerId}`, mediaId: removalMedium(card), copying: filing != null && filing.state !== "waiting",
      videos: null, journeys: null,
    };
  }));
  // ONE FOLDER IS SAID ONCE, whichever lists carry its cards, and is being copied when any of its journeys is.
  const ways = found.flatMap((one) => {
    const together = one.mediaId === null ? [one] : found.filter((other) => other.mediaId === one.mediaId);
    return together[0] === one ? [{ ...one, copying: together.some((other) => other.copying) }] : [];
  });
  return Promise.all(ways.map(async (one) => (movable(one) ? { ...one, ...await heldBy(one.mediaId) } : one)));
}

/**
 * Whether a new copy could be set aside: a staged folder, its copy to the disk not begun.
 *
 * @param one It.
 * @returns Whether it could, for an account that holds the pipeline.
 */
function movable(one: OnItsWay): one is OnItsWay & { mediaId: string } {
  return one.mediaId !== null && !one.copying && heldRights().holds("pipeline.control");
}

/**
 * The videos a staged folder holds, all of them, and the journeys that use it.
 *
 * WHAT CANNOT BE LISTED CANNOT BE CONFIRMED: the server moves the folder only on the list of what it holds.
 *
 * @param mediaId The staged medium.
 * @returns Them; no videos when they cannot be read, or belong to an account the reader does not see.
 */
async function heldBy(mediaId: string): Promise<Pick<OnItsWay, "videos" | "journeys">> {
  const answer = await readStagedFolder(mediaId);
  if (!("folder" in answer) || answer.folder.holdsOthers) return { videos: null, journeys: null };
  return { videos: answer.folder.videos, journeys: answer.folder.journeys ?? null };
}

/** Those the reader may set aside: the ones that could be, every video they hold being shown. */
export function settable(ways: readonly OnItsWay[]): OnItsWay[] {
  return ways.filter((one) => movable(one) && one.videos !== null);
}

/**
 * What the confirmation says of them, and the choice it carries.
 *
 * @param ways The new copies; null when they could not be read.
 * @param toggle Told whether they are to be set aside.
 * @returns The blocks; none when nothing is on its way.
 */
export function onTheirWayBlocks(ways: readonly OnItsWay[] | null, toggle: (checked: boolean) => void): DialogBlock[] {
  const say = (key: string, options?: Record<string, string | number>) => i18next.t(`verbs.library.delete.onItsWay.${key}`, options);
  if (ways === null) return [{ type: "warning", strong: say("unreadLead"), text: say("unread") }];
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
    ...(offered.length === 0 ? [] : [
      { type: "check" as const, label: say("choice", { count: offered.length }), checked: false, toggle },
      { type: "paragraph" as const, runs: [{ text: say("files") }] },
      ...listed(offered.flatMap((one) => one.videos ?? [])),
    ]),
  ];
}

/** What was set aside before a deletion. */
export type SetAside = {
  /** What to say after the deletion's own words, when all of it went. */
  then: string;
  /** Each new copy set aside, by its title, and where it is: said whole when the deletion did not follow. */
  said: string[];
  /** Whether every one was: false, already said, and nothing is to be deleted. */
  whole: boolean;
};

/**
 * Sets the new copies aside, before anything of the library goes.
 *
 * ONE THAT IS REFUSED STOPS THE ACT: the reader asked for both, and a deletion alone would give the film back. The
 * ones set aside before it stay there, and are named with where they are. NOT ANSWERED IS NOT REFUSED: the folder may
 * have been moved before the answer was lost, or before the move failed, so what became of it is said unknown.
 *
 * @param ways Them.
 * @returns What was set aside, and whether the deletion may follow.
 */
export async function setAsideFirst(ways: readonly OnItsWay[]): Promise<SetAside> {
  const words = (key: string, options?: Record<string, string>) => i18next.t(`verbs.library.delete.onItsWay.${key}`, options);
  const said: string[] = [];
  let waits = false;
  for (const one of ways) {
    if (one.mediaId === null) continue;
    try {
      const answer = await send<{ act?: unknown }>("POST", stagedMediaAddress(one.mediaId, "discard"),
        // THE WHOLE FOLDER WAS SHOWN: every journey that uses it is named, or the server refuses it.
        { videos: one.videos, ...(one.journeys === null ? {} : { journeys: one.journeys }) });
      const act = answer !== HELD && typeof answer?.act === "string" ? answer.act : null;
      if (act !== null) {
        waits = true;
        sayQueued("discard_staged", one.title, act);
      }
      said.push(words(act === null ? "asideNamed" : "asideNamedQueued", { title: one.title }));
    } catch (failure) {
      if (!isDeletionRefused(failure)) {
        const unknown = words("asideUnknown", { title: one.title });
        if (said.length === 0) toast?.show({ message: unknown });
        else sayAsideAlone(said, unknown);
        return { then: "", said, whole: false };
      }
      const why = neverHeldWords(failure, "verbs.library.delete.onItsWay.refused");
      if (said.length === 0) toast?.show({ message: words("nothingDeleted", { why }) });
      else sayAsideAlone(said, words("nothingDeletedNamed", { title: one.title, why }));
      return { then: "", said, whole: false };
    } finally {
      for (const queryKey of [QUEUE_KEY, STAGING_KEY, QUARANTINE_KEY])
        void sharedQueryClient?.invalidateQueries({ queryKey });
    }
  }
  return { then: words(waits ? "asideQueued" : "aside"), said, whole: true };
}

/**
 * Says what was set aside when the deletion it came before did not follow: nobody looks for a film in the quarantine
 * that no screen said was there.
 *
 * @param said What was set aside, and where it is.
 * @param then What did not happen.
 */
export function sayAsideAlone(said: readonly string[], then: string): void {
  dialog?.open({
    heading: i18next.t("verbs.library.delete.onItsWay.aloneHeading"),
    body: [...said, then].map((text): DialogBlock => ({ type: "paragraph", runs: [{ text }] })),
    actions: [{ text: i18next.t("verbs.library.delete.close"), tone: "ghost", dismiss: true }],
  });
}
