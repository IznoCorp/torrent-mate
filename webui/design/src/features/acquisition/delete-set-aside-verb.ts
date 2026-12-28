// « Supprimer » — a folder set aside, deleted from the disk (ruling 16).
//
// A REAL DELETION, NOT THE QUARANTINE « Abandonner » MAKES: the staging folder
// is removed and the deletion journaled. And nothing is destroyed without
// consent (NE-DOIT-PAS-6): the tap opens a confirmation of the Médiathèque's
// care that NAMES the folder — it has no provider identity — and says whether
// this copy is the only one; only the confirmation calls the operation.
//
// THE CASE IS READ WHEN THE CONFIRMATION OPENS, never from the day it arrived:
// the torrent may have left the download client since. A read that fails says
// « unknown », and unknown is treated as the only copy — never as a copy the
// torrent still keeps.
import i18next from "i18next";
import { registerVerb } from "../../lib/verbs";
import { dialog, toast } from "../../lib/shell-doors";
import { read, sharedQueryClient } from "../../lib/query-client";
import { refusalWords } from "../../lib/refusal";
import { queuedAct, sendVerb } from "./verb-outcome";
import { sayQueued } from "../../lib/queued-acts";
import { stagedMediaAddress, stagedMediumOf } from "../../lib/queue";

/** The words each case the read answers is said in; any other answer is unknown. */
const CASE_WORDS: Record<string, string> = { keeps_files: "caseKeepsFiles", only_copy: "caseOnlyCopy" };
const UNKNOWN_WORDS = "caseUnknown";

/** The two reads a deleted folder leaves: the queue, and the staging area. */
const LEFT = [["/api/v1/acquisition/to-handle"], ["/api/v1/staging/media"]];

/**
 * Deletes one folder, then says it is gone — or says it is held, refused, or failed.
 *
 * THE REFUSAL IS SAID, NOT THROWN. The confirming action is a promise nothing awaits, and a refusal
 * is a plain problem body: left to escape, it surfaced as an unhandled rejection a browser prints as
 * « Object », with the folder still on the disk and the reader told nothing (an account without the
 * pipeline's right confirming a dialog another account opened, the way a harness walk meets it).
 *
 * @param title The folder.
 * @param mediaId The staged medium the tapped card named.
 */
async function deleteFolder(title: string, mediaId: string | null): Promise<void> {
  const say = (key: string) => i18next.t(`verbs.acquisition.deleteStaged.${key}`, { title });
  // ADDRESSED BY THE STAGED MEDIUM the tapped card named (row 106), never re-found by its title; a
  // card no staged folder backs has nothing to delete, and says so as a failure.
  if (mediaId === null) return void toast?.show({ message: say("failed") });
  const outcome = await sendVerb("DELETE", stagedMediaAddress(mediaId));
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
 * Reads the folder's case, then opens the confirmation that names the folder and says it.
 *
 * Nothing is sent before it is confirmed. ONE ID FOR THE WHOLE FLOW: the case is read and the
 * deletion sent on the id the tapped card named, so the confirmation cannot describe one folder and
 * the deletion reach another.
 *
 * @param title The folder.
 * @param mediaId The staged medium the tapped card named; null where it named none — its case is
 *   unknown, and nothing is read.
 */
export function openDeleteConfirm(title: string, mediaId: string | null): void {
  const words = mediaId === null
    ? Promise.resolve(UNKNOWN_WORDS)
    : read<{ case: string }>(stagedMediaAddress(mediaId, "copies"))
      .then((answer) => CASE_WORDS[answer.case] ?? UNKNOWN_WORDS, () => UNKNOWN_WORDS);
  void words.then((said) => openConfirm(title, mediaId, said));
}

/**
 * Opens the confirmation, the case already read.
 *
 * @param title The folder.
 * @param mediaId The staged medium the tapped card named.
 * @param words The key of the sentence saying its case.
 */
function openConfirm(title: string, mediaId: string | null, words: string): void {
  const say = (key: string) => i18next.t(`verbs.acquisition.deleteStaged.${key}`, { title });
  dialog?.open({
    heading: say("heading"),
    body: [
      {
        type: "paragraph",
        runs: [{ text: say("bodyBefore") }, { text: title, strong: true }, { text: say("bodyAfter") }, { text: say(words) }],
      },
    ],
    actions: [
      { text: say("confirm"), tone: "danger", run: () => deleteFolder(title, mediaId) },
      { text: say("cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

// THE CARD'S OWN MEDIUM rides on the tapped act (`data-staged-medium`).
registerVerb("staging-delete", (title, element) => openDeleteConfirm(title, stagedMediumOf(element) ?? null));
