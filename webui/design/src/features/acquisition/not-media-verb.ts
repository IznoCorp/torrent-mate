// « Ce n'est pas un média » — a folder the operator says is not a medium
// (ruling 5).
//
// THE DESTINATIONS ARE THE CONFIGURATION'S, never this module's: the choice
// offers what the layer answers for the sort's non-media staging directories,
// and the folder is filed where the sort files that category. Its card leaves
// the acquisitions, and he does not see it again.
//
// THE UNDO IS THE INVERSE OPERATION. The reclassification is sent at once and
// its « Annuler » asks the layer to put the folder back — every resolve has its
// inverse (`backend-demands-architecture.md` § 9, demand C) — rather than
// holding the send, which is the shape an act with no inverse needs.
import i18next from "i18next";
import { CancelledError } from "@tanstack/react-query";
import { read, sharedQueryClient } from "../../lib/query-client";
import { registerVerb } from "../../lib/verbs";
import { refusalWords } from "../../lib/refusal";
import { sendVerb, type VerbOutcome } from "./verb-outcome";
import { bridge, icons, panel, toast } from "../../lib/shell-doors";
import { registerProducer, type PanelDescriptor } from "../../ui/panel/contract";
import type { Schemas } from "../../lib/contract-schemas";

type Destination = Schemas["StagingDestination"];

/** Where the destinations are read, and cached. */
const DESTINATION_READ = ["/api/v1/staging/destinations"];

/** The two reads a reclassified folder leaves: the queue, and the staging area. */
const LEFT = [["/api/v1/acquisition/to-handle"], ["/api/v1/staging/media"]];

// Between the folder and the destination in a choice's target: a folder name
// is the operator's disk, a destination a configured directory name.
const SEPARATOR = "|";

/**
 * Asks both reads a reclassification moves again.
 */
async function readAgain(): Promise<void> {
  for (const queryKey of LEFT) await sharedQueryClient?.invalidateQueries({ queryKey });
}

/**
 * Builds the choice: one action per destination the configuration declares.
 *
 * @param folder The folder.
 * @returns The descriptor, or null while the destinations are not read yet.
 */
function choicePanel(folder?: string): PanelDescriptor | null {
  const offered = sharedQueryClient?.getQueryData<Destination[]>(DESTINATION_READ);
  if (!folder || offered === undefined) return null;
  return {
    title: i18next.t("panels.notMedia.title"),
    meta: i18next.t("panels.notMedia.meta", { folder }),
    blocs: [
      {
        type: "actions",
        actions: offered.map((destination) => ({
          text: destination.name,
          icone: icons.folder,
          target: { reclassify: `${folder}${SEPARATOR}${destination.name}` },
        })),
      },
    ],
  };
}

/**
 * Files one folder under a destination, then offers to put it back — or says it is held, refused, or failed.
 *
 * @param folder The folder.
 * @param destination The destination's name.
 */
async function reclassify(folder: string, destination: string): Promise<void> {
  const path = `/api/v1/staging/media/${encodeURIComponent(folder)}/reclassify`;
  const sent = await sendVerb<{ destination?: string; mediaId?: string }>("POST", path, { destination });
  // HELD: the outbox keeps the filing, the folder has not moved, and there is nothing to undo yet.
  if (sent.kind === "held") return void toast?.show({ message: i18next.t("verbs.acquisition.held") });
  if (sent.kind === "refused") return void toast?.show({ message: refusalWords(sent.failure, "verbs.acquisition.refused") });
  if (sent.kind === "failed") return void toast?.show({ message: i18next.t("verbs.acquisition.failed") });
  await readAgain();
  toast?.show({
    message: i18next.t("verbs.acquisition.reclassified", { title: folder, destination: sent.answer?.destination ?? destination }),
    // THE UNDO IS ADDRESSED BY THE ID THE FILING ANSWERED (row 106): the medium is no longer at
    // the folder's old address, and its id where it was filed hashes a path the client cannot compose.
    // An answer that names none leaves nothing to address, and the undo says it failed.
    undo: () => void undoAt(sent.answer?.mediaId).then(async (undone) => {
      if (undone.kind === "held") toast?.show({ message: i18next.t("verbs.acquisition.held") });
      else if (undone.kind === "refused") toast?.show({ message: refusalWords(undone.failure, "verbs.acquisition.refused") });
      else if (undone.kind === "failed") toast?.show({ message: i18next.t("verbs.acquisition.failed") });
      else await readAgain();
    }),
  });
}

/**
 * Puts a reclassified medium back, addressed by its id where it was filed.
 *
 * @param mediaId The id the filing answered, if any.
 * @returns How the restore ended; failed, and nothing sent, without an id.
 */
function undoAt(mediaId: string | undefined): Promise<VerbOutcome<unknown>> {
  if (mediaId === undefined) return Promise.resolve({ kind: "failed" });
  return sendVerb("DELETE", `/api/v1/staging/media/${encodeURIComponent(mediaId)}/reclassify`);
}

registerProducer("not-media", { produce: choicePanel });

/**
 * Reads the destinations, then offers them for one folder.
 *
 * A read CANCELLED — the cache cleared under it — opens nothing and says
 * nothing; any other failure is left to surface.
 *
 * @param folder The folder.
 */
export function openNotMediaChoice(folder: string): void {
  void sharedQueryClient
    ?.fetchQuery({ queryKey: DESTINATION_READ, queryFn: () => read<Destination[]>(DESTINATION_READ[0]) })
    .then(() => panel.produce("not-media", folder), (failure: unknown) => {
      if (!(failure instanceof CancelledError)) throw failure;
    });
}

// The exit on the candidates screen.
registerVerb("not-media", (folder) => openNotMediaChoice(folder));

// A destination chosen: ONE SETTLEMENT for the two entries the journey stacked
// — the choice and the candidates screen — so the operator is back on
// « À traiter »; the choice is closed without unwinding (`close(true)`), as the
// identification's own settlement does.
registerVerb("reclassify", (target) => {
  const at = target.lastIndexOf(SEPARATOR);
  const entries = (panel.isOpen() ? 1 : 0) + 1;
  panel.close(true);
  bridge.rewind(entries);
  void reclassify(target.slice(0, at), target.slice(at + SEPARATOR.length));
});
