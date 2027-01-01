// « Abandonner » — a tunnel error the operator gives up on (ruling 7).
//
// ABANDONING QUARANTINES THE FOLDER: it is moved into the staging area's
// quarantine and the move journaled, never deleted. And nothing is destroyed
// without consent (NE-DOIT-PAS-6): the tap opens a confirmation that NAMES the
// medium, and only the confirmation calls the operation. EVERY VIDEO THAT MOVES IS LISTED, and the ask carries
// the list (`staged-removal.ts`). WHILE OTHER JOURNEYS USE THE FOLDER, this one's own files move alone.
//
// ON A FOLLOW'S CARD THE FOLLOW GOES ON: the release is set aside and another
// is searched (§14.1), and the confirmation says so. A one-off arrival's card
// closes.
import { isOneMedium } from "../../lib/same-medium";
import i18next from "i18next";
import { actIsTaken, whileTaken } from "../../lib/act-taken";
import { registerVerb } from "../../lib/verbs";
import { dialog, toast } from "../../lib/shell-doors";
import { closePanelOf, currentPanel } from "../../lib/panel-opening";
import { sharedQueryClient } from "../../lib/query-client";
import { refusalWords } from "../../lib/refusal";
import { queuedAct, sendVerb } from "./verb-outcome";
import { sayQueued } from "../../lib/queued-acts";
import { stagedMediaAddress, stagedMediumOf } from "../../lib/queue";
import { idOn } from "../../lib/act-ids";
import {
  absentWords, heldForOthers, isGone, leftThere, listed, readStagedFolder, removalAsk, type StagedFolder,
} from "../../lib/staged-removal";
import { leftInFolder } from "../../lib/arrival-slots";
import type { Schemas } from "../../lib/contract-schemas";
import { QUEUE_KEY, RELEASES_KEY, STAGING_KEY } from "../../lib/query-keys";

/** The reads a quarantined folder moves: the queue, the staging area and a follow's releases. */
const LEFT = [QUEUE_KEY, STAGING_KEY, RELEASES_KEY];

// The requester token of a card a follow asked for.
const ASKED_BY_FOLLOW = "follow";

/** The cards on their way and those that wait for a hand, in the queue as read. */
export function heldCards(): Schemas["QueueCard"][] {
  const held = sharedQueryClient?.getQueriesData<Partial<Schemas["AcquisitionQueue"]>>({
    queryKey: QUEUE_KEY,
  }) ?? [];
  return held.flatMap(([, queue]) => [...(queue?.arrivals ?? []), ...(queue?.inFlight ?? []), ...(queue?.blocked ?? [])]);
}

/**
 * Whether another release is searched once a card's own is given up, as the server does it: a follow goes on, and the
 * replacement of a film the library holds ends with its release.
 *
 * @param card The card.
 * @returns True when one is.
 */
export function searchesOn(card: Schemas["QueueCard"]): boolean {
  return card.requester?.via === ASKED_BY_FOLLOW && card.replacing !== true;
}

/**
 * What the confirmation says of a medium being filed: one that waits for its disk is taken out in time, one whose
 * copy has begun may be filed before the act's turn, since a copy is never cut.
 *
 * @param mediaId The staged medium.
 * @param journeyId The journey whose card asks, if any: another one's filing of the same folder is not its own.
 * @returns The sentence's key, or null for a medium no filing holds.
 */
function filingSaid(mediaId: string | null, journeyId: string | null): "bodyWaiting" | "bodyCopying" | null {
  if (mediaId === null) return null;
  const filing = heldCards()
    .find((card) => card.mediaId === mediaId && (journeyId === null || card.journeyId === journeyId))?.ladder?.find((rung) => rung.filing != null)?.filing;
  return filing == null ? null : filing.state === "waiting" ? "bodyWaiting" : "bodyCopying";
}

/** Reads again what a folder that left the staging moves. */
async function readAgain(): Promise<void> {
  for (const queryKey of LEFT) await sharedQueryClient?.invalidateQueries({ queryKey });
}

/**
 * Quarantines one folder, then says where it went — or says it is held, refused, or failed.
 *
 * @param mediaId The staged medium the tapped card named, never re-found by its title (row 106).
 * @param journeyId The journey whose card was tapped, if any.
 * @param folder What was confirmed: what it is named, and the videos it listed.
 * @param tappedIn The panel the act was tapped in, which offers acts on a folder that is no longer there.
 */
async function quarantine(
  mediaId: string, journeyId: string | null, { label: title, videos, staying }: StagedFolder, tappedIn: number | null,
): Promise<void> {
  const say = (key: string) => i18next.t(`verbs.acquisition.abandon.${key}`, { title });
  const outcome = await sendVerb("POST", stagedMediaAddress(mediaId, "discard"), removalAsk(videos, journeyId));
  // HELD: the outbox keeps the quarantine, the folder has not moved, and the reads are not asked again.
  if (outcome.kind === "held") return void toast?.show({ message: say("held") });
  if (outcome.kind === "refused") {
    const absent = absentWords(outcome.failure, title);
    if (absent !== undefined) {
      await readAgain();
      // NOTHING IS LEFT TO ABANDON: the server ended what waited on the folder, and its card goes with it.
      if (isGone(outcome.failure)) closePanelOf(tappedIn);
      return void toast?.show({ message: absent });
    }
    return void toast?.show({ message: refusalWords(outcome.failure, "verbs.acquisition.abandon.refused") });
  }
  if (outcome.kind === "failed") {
    // NEVER HELD, AND NO ANSWER: the request may still have reached the server, so what the reader
    // sees is read again and the next answer shows the truth.
    for (const queryKey of LEFT) await sharedQueryClient?.invalidateQueries({ queryKey, refetchType: "none" });
    return void toast?.show({ message: say("unconfirmed") });
  }
  await readAgain();
  // THE ACT IS TAKEN, now or at its turn: the panel it was tapped in has nothing more to offer.
  closePanelOf(tappedIn);
  const queued = queuedAct(outcome.answer);
  if (queued !== null) return sayQueued("discard_staged", title, queued);
  // NO PATH: where the server keeps it, with a number for a name, tells the reader nothing.
  toast?.show({ message: say(staying != null && videos?.length === 0 ? "doneNone" : "done") });
}

/**
 * Whether the medium of the folder or journey given up is still searched for, by one of its cards. By its identity,
 * never its title: a search of another medium of that title promised its return.
 *
 * @param mediaId The staged medium given up.
 * @param journeyId The journey the tapped card named, if any.
 * @returns True when a card of that medium searches on.
 */
function stillSearched(mediaId: string, journeyId: string | null): boolean {
  const cards = heldCards();
  const tapped = cards.find((card) => (journeyId !== null && card.journeyId === journeyId) || card.mediaId === mediaId);
  return tapped !== undefined && cards.some((card) => searchesOn(card) && (card === tapped || isOneMedium(tapped, card)));
}

/**
 * Opens the confirmation that lists what moves; nothing is sent before it is confirmed.
 *
 * A CARD NO STAGED FOLDER BACKS, or a folder whose read failed, has nothing that can be listed: each says its own
 * cause, and nothing is offered.
 *
 * SENT ONCE: while the server has not answered, the act tapped again asks nothing and says it is under way.
 *
 * @param title The medium.
 * @param mediaId The staged medium the tapped card named; null where it named none.
 * @param journeyId The journey the tapped card named, if any: its own files go alone while others use the folder.
 * @param control The act tapped, busy until the answer.
 */
async function openAbandonConfirm(
  title: string, mediaId: string | null, journeyId: string | null, control?: HTMLElement,
): Promise<void> {
  const tappedIn = currentPanel();
  const say = (key: string, name = title) => i18next.t(`verbs.acquisition.abandon.${key}`, { title: name });
  const filing = filingSaid(mediaId, journeyId);
  const act = `abandon:${mediaId ?? title}:${journeyId ?? ""}`;
  if (actIsTaken(act)) {
    return void toast?.show({ message: i18next.t("message.underWay", { act: say("confirm") }), standing: true });
  }
  if (mediaId === null) return void toast?.show({ message: say("noFolder") });
  const answer = await readStagedFolder(mediaId, journeyId);
  if ("failed" in answer) return void toast?.show({ message: say("failed") });
  if ("refusal" in answer) {
    const absent = absentWords(answer.refusal, title);
    if (absent !== undefined) await readAgain();
    return void toast?.show({ message: absent ?? refusalWords(answer.refusal, "verbs.acquisition.abandon.refused") });
  }
  const { folder } = answer;
  const cancel = { text: say("cancel"), tone: "ghost" as const, dismiss: true };
  if (folder.holdsOthers) return void dialog?.open({ heading: say("heading"), body: [heldForOthers()], actions: [cancel] });
  const alone = folder.staying != null;
  // WHOSE THE VIDEOS ARE COULD NOT BE READ: nothing can be named as going, so nothing is offered.
  if (alone && folder.videos === null) {
    const text = i18next.t("verbs.acquisition.stagedRemoval.partUnread");
    return void dialog?.open({ heading: say("heading"), body: [{ type: "paragraph", runs: [{ text }] }], actions: [cancel] });
  }
  const none = alone && folder.videos?.length === 0;
  const left = alone ? leftInFolder(heldCards(), mediaId, journeyId) : undefined;
  dialog?.open({
    heading: say("heading", folder.label),
    body: [
      {
        type: "paragraph",
        runs: [
          ...(none ? [{ text: say("bodyNone") }] : [
            { text: say(alone ? "ownBefore" : "bodyBefore") },
            { text: folder.label, strong: true },
            { text: say(alone ? "ownAfter" : "bodyAfter") },
          ]),
          // ITS CARD NAMED THEM ALL: what this act does not settle is said to stay.
          ...(left === undefined ? [] : [{ text: i18next.t("verbs.acquisition.abandon.bodyLeft", { left }) }]),
          ...(filing === null ? [] : [{ text: say(filing) }]),
          ...(folder.videos === null ? [{ text: say("unreadable") }] : []),
          ...(stillSearched(mediaId, journeyId) ? [{ text: say("bodyFollow") }] : []),
        ],
      },
      ...listed(folder.videos ?? []),
      ...leftThere(folder.staying),
    ],
    actions: [
      {
        text: say(none ? "confirmNone" : "confirm"), tone: "danger",
        run: () => whileTaken(act, null, control, () => quarantine(mediaId, journeyId, folder, tappedIn)),
      },
      cancel,
    ],
  });
}

// THE CARD'S OWN MEDIUM rides on the tapped act (`data-staged-medium`); an act drawn from no card
// names none, and the act says there is no folder rather than guess one.
registerVerb("journey-abandon", (title, element) => void openAbandonConfirm(title, stagedMediumOf(element) ?? null, idOn(element, "journeyId"), element));
