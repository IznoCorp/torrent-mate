// « Corriger » — the act of a settled decision's block (L24 S5, DOIT-7).
//
// ONE ACT FOR BOTH AUTHORS (OPEN 7 = A). On an identification the engine made
// alone it CREATES the decision — `enqueueForResolution` — and on the
// operator's own choice it RE-OPENS that decision by its id —
// `reopenDecision`, on a shelved medium's sheet too (OPEN 8 = A). Either way
// the candidates screen opens on a decision that waits WITH its candidates, or
// on the pre-filled manual search when the providers offered none (§ 3): the
// call comes BEFORE the screen, never a screen opened on nothing.
//
// THE ENQUEUE IS ADDRESSED BY THE DECISION'S STAGED MEDIUM (`mediaId`), never its folder's name,
// which names nothing the server knows.
//
// A DECISION NAMING NONE IS A FILED MEDIUM'S, AND OPENING ITS SCREEN WRITES NOTHING. The re-opening went with
// the tap: a screen looked at and left kept the film in « À traiter » as if nobody had recognised it, and its
// sheet had lost the act. The screen opens on what the medium's folders hold, and the choice alone corrects it.
//
// A MEDIUM NO DECISION NAMES IS CORRECTED THE SAME WAY, from its sheet, and a folder no id names from its row of the
// library (« Identifier »).
//
// A refused call opens nothing, and says why in the interface's OWN sentence
// for that kind of refusal — never the server's text, which is English and
// written for a log (« reopenDecision is set to answer 404 »).
import i18next from "i18next";
import { alreadyDoneWords } from "../../lib/already-done";
import type { QueryClient } from "@tanstack/react-query";
import { whileTaken } from "../../lib/act-taken";
import { identityName, identityQuery, type IdentityTarget } from "../../lib/library-identity";
import { HELD, isRequestFailure, send } from "../../lib/query-client";
import { refusalCode, refusalKey, refusalWords } from "../../lib/refusal";
import { registerVerb } from "../../lib/verbs";
import { screens, toast } from "../../lib/shell-doors";
import { stagedMediaAddress } from "../../lib/queue";
import { store } from "../../lib/store-access";
import { sayQueued } from "../../lib/queued-acts";
import { folderTitle } from "../../lib/titles";
import { queuedAct } from "./verb-outcome";
import type { Decisions } from "./decision-queries";
import type { Correction } from "./pending-decision";
import { DECISIONS_KEY } from "../../lib/query-keys";

/** The refusal of a medium its journey is copying to the library. */
const FILING = "decision.filing";

/** The kinds of refusal the interface words, by the status that says each. */
const REFUSAL_KIND: Record<number, "gone" | "conflict"> = { 404: "gone", 409: "conflict" };

/**
 * The interface's sentence for a refused correction.
 *
 * @param error What the send threw.
 * @returns The sentence for its kind — the thing gone, a conflict, or any other refusal.
 */
function refusalSentence(error: unknown): string {
  // A MEDIUM BEING FILED is told so, with where its correction goes on: « it has changed » said neither.
  if (isRequestFailure(error) && refusalCode(error) === FILING) return i18next.t(refusalKey(FILING));
  const kind = (isRequestFailure(error) ? REFUSAL_KIND[error.status] : undefined) ?? "other";
  return i18next.t(`verbs.decision.correctRefused.${kind}`);
}

/** What the correction of one medium is known by, among the acts in progress. */
const OPENING = "library-identity";

/**
 * Opens the screen a medium of the library is corrected on, once what it starts from is read. Nothing is written.
 *
 * READ BEFORE THE SCREEN: it opens on the files that would leave the folder and on what the providers offer, never on
 * « no medium identified ». A read refused opens nothing and says why.
 *
 * @param client The cache the surfaces read.
 * @param target The medium.
 * @param control The control tapped.
 */
async function openCorrection(client: QueryClient, target: IdentityTarget, control?: Element | null): Promise<void> {
  await whileTaken(`${OPENING}:${identityName(target)}`, i18next.t("verbs.decision.opening"), control, async () => {
    try {
      const [shown] = (await client.fetchQuery(identityQuery(target))).folders;
      store.write({ resolveCorrection: { folder: shown.path, target } satisfies Correction });
      screens.resolution(shown.path);
    } catch (error) {
      toast?.show({ message: refusalWords(error, "verbs.decision.openingRefused") });
    }
  });
}

/**
 * The medium a sheet's « Corriger » names.
 *
 * @param value `kind:provider:id`, as the block writes it.
 * @returns The target.
 */
export function sheetTarget(value: string): IdentityTarget {
  const [kind, provider, ...id] = value.split(":");
  return { ref: { provider, providerId: id.join(":") }, kind } as IdentityTarget;
}

/**
 * Sends one settled decision back to arbitration, then opens it; a filed medium's is only opened.
 *
 * @param client The cache the surfaces read.
 * @param decisionId The settled decision the block names.
 * @param control The control tapped.
 */
async function correct(client: QueryClient, decisionId: string, control?: Element | null): Promise<void> {
  const decision = client
    .getQueryData<Decisions>(DECISIONS_KEY)
    ?.settled.find((settled) => settled.id === decisionId);
  if (decision === undefined) return;
  if (decision.mediaId === null) return openCorrection(client, { decisionId: decision.id }, control);
  const address = decision.settledBy === "engine"
    ? stagedMediaAddress(decision.mediaId, "enqueue")
    : `/api/v1/decisions/${encodeURIComponent(decision.id)}/reopen`;
  try {
    const answered = await send("POST", address);
    if (answered === HELD) {
      toast?.show({ message: i18next.t("verbs.decision.correctHeld") });
      return;
    }
    // IT WAITS ITS TURN: there is no decision to open yet; its outcome says when there is.
    const queued = queuedAct(answered);
    if (queued !== null) return sayQueued("enqueue_staged", folderTitle(decision.folder), queued);
    // THE PENDING DECISION IS IN THE CACHE BEFORE THE SCREEN READS IT, so the
    // screen opens on its candidates rather than on « no medium identified ».
    await client.refetchQueries({ queryKey: DECISIONS_KEY });
    // ON THE FOLDER THE SERVER ANSWERED: one filed since the screen was read moved to its library folder.
    const { folder } = answered as { folder?: unknown };
    screens.resolution(typeof folder === "string" ? folder : decision.folder);
  } catch (error) {
    const done = address.startsWith(stagedMediaAddress("")) ? alreadyDoneWords(error, "sorted") : undefined;
    if (done !== undefined) await client.refetchQueries({ queryKey: DECISIONS_KEY });
    toast?.show({ message: done ?? refusalSentence(error) });
  }
}

/**
 * Declares « Corriger » and « Identifier » to the tap registry.
 *
 * @param client The cache the surfaces read.
 */
export function installCorrectVerb(client: QueryClient): void {
  registerVerb("decision-correct", (decisionId, element) => correct(client, decisionId, element));
  registerVerb("library-correct", (medium, element) => openCorrection(client, sheetTarget(medium), element));
  registerVerb("library-identify", (folder, element) => openCorrection(client, { folder }, element));
}
