// « Abandonner » — a tunnel error the operator gives up on (ruling 7).
//
// ABANDONING QUARANTINES THE FOLDER: it is moved into the staging area's
// quarantine and the move journaled, never deleted. And nothing is destroyed
// without consent (NE-DOIT-PAS-6): the tap opens a confirmation that NAMES the
// medium, and only the confirmation calls the operation. EVERY VIDEO THAT MOVES IS LISTED, and the ask carries
// the list (`staged-removal.ts`).
//
// ON A FOLLOW'S CARD THE FOLLOW GOES ON: the release is set aside and another
// is searched (§14.1), and the confirmation says so. A one-off arrival's card
// closes.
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
import type { DialogBlock } from "../../ui/dialog/contract";
import { readStagedFolder, removalOf, type Removal } from "./staged-removal";
import type { Schemas } from "../../lib/contract-schemas";

/** The reads a quarantined folder moves: the queue, the staging area and a follow's releases. */
const LEFT = [["/api/v1/acquisition/to-handle"], ["/api/v1/staging/media"], ["/api/v1/acquisition/releases"]];

// The requester token of a card a follow asked for.
const ASKED_BY_FOLLOW = "follow";

/**
 * Whether the card a title names was asked for by a follow, in the queue as read.
 *
 * @param title The medium.
 * @returns True when a follow asked for it.
 */
function askedByFollow(title: string): boolean {
  const held = sharedQueryClient?.getQueriesData<Partial<Schemas["AcquisitionQueue"]>>({
    queryKey: ["/api/v1/acquisition/to-handle"],
  }) ?? [];
  return held.some(([, queue]) => [...(queue?.arrivals ?? []), ...(queue?.blocked ?? [])]
    .some((card) => card.title === title && card.requester?.via === ASKED_BY_FOLLOW));
}

/**
 * Quarantines one folder, or one journey's part of it, then says where it went — or says it is held, refused, or failed.
 *
 * @param mediaId The staged medium the tapped card named, never re-found by its title (row 106).
 * @param removal What was confirmed: what it is named, and the videos it listed.
 * @param tappedIn The panel the act was tapped in, which offers acts on a folder that is no longer there.
 */
async function quarantine(mediaId: string, { label: title, ask }: Removal, tappedIn: number | null): Promise<void> {
  const say = (key: string) => i18next.t(`verbs.acquisition.abandon.${key}`, { title });
  const outcome = await sendVerb("POST", stagedMediaAddress(mediaId, "discard"), ask);
  // HELD: the outbox keeps the quarantine, the folder has not moved, and the reads are not asked again.
  if (outcome.kind === "held") return void toast?.show({ message: say("held") });
  if (outcome.kind === "refused") {
    return void toast?.show({ message: refusalWords(outcome.failure, "verbs.acquisition.abandon.refused") });
  }
  if (outcome.kind === "failed") {
    // NEVER HELD, AND NO ANSWER: the request may still have reached the server, so what the reader
    // sees is read again and the next answer shows the truth.
    for (const queryKey of LEFT) await sharedQueryClient?.invalidateQueries({ queryKey, refetchType: "none" });
    return void toast?.show({ message: say("failed") });
  }
  for (const queryKey of LEFT) await sharedQueryClient?.invalidateQueries({ queryKey });
  // THE ACT IS TAKEN, now or at its turn: the panel it was tapped in has nothing more to offer.
  closePanelOf(tappedIn);
  const queued = queuedAct(outcome.answer);
  if (queued !== null) return sayQueued("discard_staged", title, queued);
  // NO PATH: where the server keeps it, with a number for a name, tells the reader nothing.
  toast?.show({ message: say("done") });
}

/**
 * Opens the confirmation that lists what moves; nothing is sent before it is confirmed.
 *
 * A CARD NO STAGED FOLDER BACKS, or a folder whose read failed, has nothing that can be listed: it says so, and
 * nothing is offered.
 *
 * SENT ONCE: while the server has not answered, the act tapped again asks nothing and says it is under way.
 *
 * @param title The medium.
 * @param mediaId The staged medium the tapped card named; null where it named none.
 * @param control The act tapped, busy until the answer.
 */
async function openAbandonConfirm(title: string, mediaId: string | null, control?: HTMLElement): Promise<void> {
  const tappedIn = currentPanel();
  const say = (key: string, name = title) => i18next.t(`verbs.acquisition.abandon.${key}`, { title: name });
  const act = `abandon:${mediaId ?? title}`;
  if (actIsTaken(act)) {
    return void toast?.show({ message: i18next.t("message.underWay", { act: say("confirm") }), standing: true });
  }
  const answer = mediaId === null ? null : await readStagedFolder(mediaId);
  if (mediaId === null || answer === null || "failed" in answer) return void toast?.show({ message: say("failed") });
  if ("refusal" in answer) {
    return void toast?.show({ message: refusalWords(answer.refusal, "verbs.acquisition.abandon.refused") });
  }
  const { folder } = answer;
  const sentence = (before: string, after: string) => (label: string): DialogBlock => ({
    type: "paragraph",
    runs: [
      { text: say(before) },
      { text: label, strong: true },
      { text: say(after) },
      ...(folder.videos === null ? [{ text: say("unreadable") }] : []),
      ...(askedByFollow(title) ? [{ text: say("bodyFollow") }] : []),
    ],
  });
  const { body, chosen, choice, offered, large } = removalOf(folder, idOn(control, "journeyId"), {
    whole: sentence("bodyBefore", "bodyAfter"),
    part: sentence("partBefore", "partAfter"),
    after: () => null,
  });
  if (!offered) {
    return void dialog?.open({ heading: say("heading"), body, actions: [{ text: say("cancel"), tone: "ghost", dismiss: true }] });
  }
  dialog?.open({
    heading: choice ? say("headingChoice") : say("heading", folder.label),
    ...(large ? { size: "full" as const } : {}),
    body,
    actions: [
      {
        text: say("confirm"), tone: "danger", afterChoice: true,
        run: () => {
          const removal = chosen();
          return removal === null ? undefined : whileTaken(act, null, control, () => quarantine(mediaId, removal, tappedIn));
        },
      },
      { text: say("cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

// THE CARD'S OWN MEDIUM rides on the tapped act (`data-staged-medium`); an act drawn from no card
// names none, and the act says it failed rather than guess a folder.
registerVerb("journey-abandon", (title, element) => void openAbandonConfirm(title, stagedMediumOf(element) ?? null, element));
