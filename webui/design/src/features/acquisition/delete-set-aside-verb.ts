// « Supprimer » — a folder set aside, deleted from the disk (ruling 16).
//
// A REAL DELETION, NOT THE QUARANTINE « Abandonner » MAKES: the staging folder
// is removed and the deletion journaled. And nothing is destroyed without
// consent (NE-DOIT-PAS-6): the tap opens a confirmation of the Médiathèque's
// care that NAMES the folder — it has no provider identity — and says whether
// this copy is the only one; only the confirmation calls the operation. EVERY VIDEO THAT GOES IS LISTED, and
// the ask carries the list (`staged-removal.ts`): what is confirmed is exactly what goes.
//
// THE CASE IS READ WHEN THE CONFIRMATION OPENS, never from the day it arrived:
// the torrent may have left the download client since. A read that fails says
// « unknown », and unknown is treated as the only copy — never as a copy the
// torrent still keeps.
import i18next from "i18next";
import { registerVerb } from "../../lib/verbs";
import { dialog, toast } from "../../lib/shell-doors";
import { sharedQueryClient } from "../../lib/query-client";
import { refusalWords } from "../../lib/refusal";
import { queuedAct, sendVerb } from "./verb-outcome";
import { sayQueued } from "../../lib/queued-acts";
import { stagedMediaAddress, stagedMediumOf } from "../../lib/queue";
import { idOn } from "../../lib/act-ids";
import type { DialogBlock } from "../../ui/dialog/contract";
import { readStagedFolder, removalOf, type Removal } from "./staged-removal";

/** The words each case the read answers is said in; any other answer is unknown. */
const CASE_WORDS: Record<string, string> = { keeps_files: "caseKeepsFiles", only_copy: "caseOnlyCopy" };
const UNKNOWN_WORDS = "caseUnknown";

/** The two reads a deleted folder leaves: the queue, and the staging area. */
const LEFT = [["/api/v1/acquisition/to-handle"], ["/api/v1/staging/media"]];

/**
 * Deletes one folder, or one journey's part of it, then says it is gone — or says it is held, refused, or failed.
 *
 * THE REFUSAL IS SAID, NOT THROWN. The confirming action is a promise nothing awaits, and a refusal
 * is a plain problem body: left to escape, it surfaced as an unhandled rejection a browser prints as
 * « Object », with the folder still on the disk and the reader told nothing (an account without the
 * pipeline's right confirming a dialog another account opened).
 *
 * @param mediaId The staged medium the tapped card named, never re-found by its title (row 106).
 * @param removal What was confirmed: what it is named, and the videos it listed.
 */
async function deleteStaged(mediaId: string, { label: title, ask }: Removal): Promise<void> {
  const say = (key: string) => i18next.t(`verbs.acquisition.deleteStaged.${key}`, { title });
  const outcome = await sendVerb("DELETE", stagedMediaAddress(mediaId), ask);
  // HELD: the outbox keeps the deletion, the folder is still on the disk, and nothing is read again.
  if (outcome.kind === "held") return void toast?.show({ message: say("held") });
  if (outcome.kind === "refused") {
    return void toast?.show({ message: refusalWords(outcome.failure, "verbs.acquisition.deleteStaged.refused") });
  }
  if (outcome.kind === "failed") {
    // NEVER HELD, AND NO ANSWER: the request may still have reached the server, so what the reader
    // sees is read again and the next answer shows the truth.
    for (const queryKey of LEFT) await sharedQueryClient?.invalidateQueries({ queryKey, refetchType: "none" });
    return void toast?.show({ message: say("failed") });
  }
  for (const queryKey of LEFT) await sharedQueryClient?.invalidateQueries({ queryKey });
  const queued = queuedAct(outcome.answer);
  if (queued !== null) return sayQueued("delete_staged", title, queued);
  toast?.show({ message: say("done") });
}

/**
 * Reads what the folder holds, then opens the confirmation that lists it.
 *
 * Nothing is sent before it is confirmed. ONE ID FOR THE WHOLE FLOW: the folder is read and the deletion sent on
 * the id the tapped card named, so the confirmation cannot describe one folder and the deletion reach another.
 *
 * WHAT CANNOT BE LISTED IS NOT DELETED: a folder no card named, that could not be read, or that holds none of the
 * reader's own files, opens a confirmation that says so and offers nothing.
 *
 * @param title The card's title.
 * @param mediaId The staged medium the tapped card named; null where it named none.
 * @param journeyId The journey of the tapped card, whose own videos come first; null where it named none.
 */
async function openDeleteConfirm(title: string, mediaId: string | null, journeyId: string | null = null): Promise<void> {
  const say = (key: string, name = title) => i18next.t(`verbs.acquisition.deleteStaged.${key}`, { title: name });
  const nothing = (body: DialogBlock[]) => void dialog?.open({
    heading: say("heading"), body, actions: [{ text: say("cancel"), tone: "ghost", dismiss: true }],
  });
  const sayAlone = (text: string) => nothing([{ type: "paragraph", runs: [{ text }] }]);
  const answer = mediaId === null ? null : await readStagedFolder(mediaId);
  if (mediaId === null || answer === null || "failed" in answer) return sayAlone(say("unread"));
  if ("refusal" in answer) return sayAlone(refusalWords(answer.refusal, "verbs.acquisition.deleteStaged.unread"));
  const { folder } = answer;
  if (folder.videos === null) return sayAlone(say("unread"));
  const sentence = (before: string, after: string) => (label: string): DialogBlock => ({
    type: "paragraph", runs: [{ text: say(before) }, { text: label, strong: true }, { text: say(after) }],
  });
  const { body, chosen, choice, offered, large } = removalOf(folder, journeyId, {
    whole: sentence("bodyBefore", "bodyAfter"),
    part: sentence("partBefore", "partAfter"),
    after: (copies) => ({ type: "paragraph", runs: [{ text: say(CASE_WORDS[copies] ?? UNKNOWN_WORDS) }] }),
  });
  if (!offered) return nothing(body);
  dialog?.open({
    heading: choice ? say("headingChoice") : say("heading", folder.label),
    ...(large ? { size: "full" as const } : {}),
    body,
    actions: [
      {
        text: say("confirm"), tone: "danger", afterChoice: true,
        run: () => { const removal = chosen(); return removal === null ? undefined : deleteStaged(mediaId, removal); },
      },
      { text: say("cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

// THE CARD'S OWN MEDIUM AND JOURNEY ride on the tapped act (`data-staged-medium`, `data-journey-id`).
registerVerb("staging-delete", (title, element) =>
  void openDeleteConfirm(title, stagedMediumOf(element) ?? null, idOn(element, "journeyId")));
