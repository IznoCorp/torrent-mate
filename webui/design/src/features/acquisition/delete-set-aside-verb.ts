// « Supprimer » — a folder set aside, deleted from the disk (ruling 16).
//
// A REAL DELETION, NOT THE QUARANTINE « Abandonner » MAKES: the staging folder
// is removed and the deletion journaled. And nothing is destroyed without
// consent (NE-DOIT-PAS-6): the tap opens a confirmation of the Médiathèque's
// care that NAMES the folder — it has no provider identity — and says whether
// this copy is the only one; only the confirmation calls the operation. EVERY VIDEO THAT GOES IS LISTED, and
// the ask carries the list (`staged-removal.ts`): what is confirmed is exactly what goes. WHILE OTHER JOURNEYS USE
// THE FOLDER, this one's own files go alone.
//
// THE CASE IS READ WHEN THE CONFIRMATION OPENS, never from the day it arrived:
// the torrent may have left the download client since. A read that fails says
// « unknown », and unknown is treated as the only copy — never as a copy the
// torrent still keeps.
import i18next from "i18next";
import { actIsTaken, whileTaken } from "../../lib/act-taken";
import { registerVerb } from "../../lib/verbs";
import { dialog, toast } from "../../lib/shell-doors";
import { sharedQueryClient } from "../../lib/query-client";
import { refusalWords } from "../../lib/refusal";
import { queuedAct, sendVerb } from "./verb-outcome";
import { sayQueued } from "../../lib/queued-acts";
import { stagedMediaAddress, stagedMediumOf } from "../../lib/queue";
import type { DialogBlock } from "../../ui/dialog/contract";
import { idOn } from "../../lib/act-ids";
import { leftInFolder } from "../../lib/arrival-slots";
import { heldCards } from "./abandon-verb";
import {
  absentWords, heldForOthers, leftThere, listed, readStagedFolder, removalAsk, type StagedFolder,
} from "../../lib/staged-removal";
import { QUEUE_KEY, STAGING_KEY } from "../../lib/query-keys";

/** The words each case the read answers is said in; any other answer is unknown. */
const CASE_WORDS: Record<string, string> = { keeps_files: "caseKeepsFiles", only_copy: "caseOnlyCopy" };
const UNKNOWN_WORDS = "caseUnknown";

/** The two reads a deleted folder leaves: the queue, and the staging area. */
const LEFT = [QUEUE_KEY, STAGING_KEY];

/** Reads again what a folder that left the staging moves. */
async function readAgain(): Promise<void> {
  for (const queryKey of LEFT) await sharedQueryClient?.invalidateQueries({ queryKey });
}

/**
 * Deletes one folder, then says it is gone — or says it is held, refused, or failed.
 *
 * THE REFUSAL IS SAID, NOT THROWN. The confirming action is a promise nothing awaits, and a refusal
 * is a plain problem body: left to escape, it surfaced as an unhandled rejection a browser prints as
 * « Object », with the folder still on the disk and the reader told nothing (an account without the
 * pipeline's right confirming a dialog another account opened).
 *
 * @param mediaId The staged medium the tapped card named, never re-found by its title (row 106).
 * @param journeyId The journey whose card was tapped, if any.
 * @param folder What was confirmed: what it is named, and the videos it listed.
 */
async function deleteStaged(
  mediaId: string, journeyId: string | null, { label: title, videos, staying }: StagedFolder,
): Promise<void> {
  const say = (key: string) => i18next.t(`verbs.acquisition.deleteStaged.${key}`, { title });
  const outcome = await sendVerb("DELETE", stagedMediaAddress(mediaId), removalAsk(videos, journeyId));
  // HELD: the outbox keeps the deletion, the folder is still on the disk, and nothing is read again.
  if (outcome.kind === "held") return void toast?.show({ message: say("held") });
  if (outcome.kind === "refused") {
    const absent = absentWords(outcome.failure, title);
    if (absent !== undefined) await readAgain();
    return void toast?.show({ message: absent ?? refusalWords(outcome.failure, "verbs.acquisition.deleteStaged.refused") });
  }
  if (outcome.kind === "failed") {
    // NEVER HELD, AND NO ANSWER: the request may still have reached the server, so what the reader
    // sees is read again and the next answer shows the truth.
    for (const queryKey of LEFT) await sharedQueryClient?.invalidateQueries({ queryKey, refetchType: "none" });
    return void toast?.show({ message: say("failed") });
  }
  await readAgain();
  const queued = queuedAct(outcome.answer);
  if (queued !== null) return sayQueued("delete_staged", title, queued);
  toast?.show({ message: say(staying != null && videos?.length === 0 ? "doneNone" : "done") });
}

/**
 * Reads what the folder holds, then opens the confirmation that lists it.
 *
 * Nothing is sent before it is confirmed. ONE ID FOR THE WHOLE FLOW: the folder is read and the deletion sent on
 * the id the tapped card named, so the confirmation cannot describe one folder and the deletion reach another.
 *
 * WHAT CANNOT BE LISTED IS NOT DELETED: a folder no card named, that could not be read, or that holds files
 * another account asked for, opens a confirmation that says so and offers nothing.
 *
 * SENT ONCE: while the server has not answered, the act tapped again asks nothing and says it is under way.
 *
 * @param title The card's title.
 * @param mediaId The staged medium the tapped card named; null where it named none.
 * @param journeyId The journey the tapped card named, if any: its own files go alone while others use the folder.
 * @param control The act tapped, busy until the answer.
 */
async function openDeleteConfirm(
  title: string, mediaId: string | null, journeyId: string | null, control?: HTMLElement,
): Promise<void> {
  const say = (key: string, name = title) => i18next.t(`verbs.acquisition.deleteStaged.${key}`, { title: name });
  const act = `delete-staged:${mediaId ?? title}:${journeyId ?? ""}`;
  if (actIsTaken(act)) {
    return void toast?.show({ message: i18next.t("message.underWay", { act: say("confirm") }), standing: true });
  }
  const nothing = (body: DialogBlock[]) => void dialog?.open({
    heading: say("heading"), body, actions: [{ text: say("cancel"), tone: "ghost", dismiss: true }],
  });
  const sayAlone = (text: string) => nothing([{ type: "paragraph", runs: [{ text }] }]);
  const answer = mediaId === null ? null : await readStagedFolder(mediaId, journeyId);
  if (mediaId === null || answer === null || "failed" in answer) return sayAlone(say("unread"));
  if ("refusal" in answer) {
    const absent = absentWords(answer.refusal, title);
    // THE CARD THAT OFFERED IT IS OUT OF DATE: read again, it leaves.
    if (absent !== undefined) await readAgain();
    return sayAlone(absent ?? refusalWords(answer.refusal, "verbs.acquisition.deleteStaged.unread"));
  }
  const { folder } = answer;
  if (folder.holdsOthers) return nothing([heldForOthers()]);
  if (folder.videos === null) return sayAlone(say("unread"));
  const alone = folder.staying != null;
  const none = alone && folder.videos.length === 0;
  const left = alone ? leftInFolder(heldCards(), mediaId, journeyId) : undefined;
  dialog?.open({
    heading: say("heading", folder.label),
    body: [
      { type: "paragraph", runs: [
        ...(none ? [{ text: say("bodyNone") }] : [
          { text: say(alone ? "ownBefore" : "bodyBefore") }, { text: folder.label, strong: true },
          { text: say(alone ? "ownAfter" : "bodyAfter") },
        ]),
        // ITS CARD NAMED THEM ALL: what this act does not take is said to stay, set aside.
        ...(left === undefined ? [] : [{ text: i18next.t("verbs.acquisition.deleteStaged.bodyLeft", { left }) }]),
      ] },
      ...listed(folder.videos),
      ...(none ? [] : [{ type: "paragraph" as const, runs: [{ text: say(alone && folder.case === "only_copy" ? "caseOnlyOwn"
        : alone && folder.case === "keeps_files" ? "caseKeepsOwn" : CASE_WORDS[folder.case] ?? UNKNOWN_WORDS) }] }]),
      ...leftThere(folder.staying),
    ],
    actions: [
      {
        text: say(none ? "confirmNone" : "confirm"), tone: "danger",
        run: () => whileTaken(act, null, control, () => deleteStaged(mediaId, journeyId, folder)),
      },
      { text: say("cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

// THE CARD'S OWN MEDIUM rides on the tapped act (`data-staged-medium`).
registerVerb("staging-delete", (title, element) => void openDeleteConfirm(title, stagedMediumOf(element) ?? null, idOn(element, "journeyId"), element));
