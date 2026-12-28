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
// which names nothing the server knows. A decision naming none has nothing in the staging area to
// send back: the block offers no « Corriger », and the verb refuses.
//
// A refused call opens nothing, and says why in the interface's OWN sentence
// for that kind of refusal — never the server's text, which is English and
// written for a log (« reopenDecision is set to answer 404 »).
import i18next from "i18next";
import type { QueryClient } from "@tanstack/react-query";
import { HELD, isRequestFailure, send } from "../../lib/query-client";
import { registerVerb } from "../../lib/verbs";
import { screens, toast } from "../../lib/shell-doors";
import { stagedMediaAddress } from "../../lib/queue";
import { sayQueued } from "../../lib/queued-acts";
import { folderTitle } from "../../lib/titles";
import { queuedAct } from "./verb-outcome";
import type { Decisions } from "./decision-queries";
import type { SettledDecision } from "./types";

/** The kinds of refusal the interface words, by the status that says each. */
const REFUSAL_KIND: Record<number, "gone" | "conflict"> = { 404: "gone", 409: "conflict" };

/**
 * The interface's sentence for a refused correction.
 *
 * @param error What the send threw.
 * @returns The sentence for its kind — the thing gone, a conflict, or any other refusal.
 */
function refusalSentence(error: unknown): string {
  const kind = (isRequestFailure(error) ? REFUSAL_KIND[error.status] : undefined) ?? "other";
  return i18next.t(`verbs.decision.correctRefused.${kind}`);
}

/**
 * Whether a settled decision can be sent back to arbitration.
 *
 * @param decision The settled decision.
 * @returns True for the operator's own choice, re-opened by its id; for the engine's, only while the
 *   decision names its staged medium.
 */
export function correctable(decision: Pick<SettledDecision, "settledBy" | "mediaId">): boolean {
  return decision.settledBy !== "engine" || decision.mediaId !== null;
}

/**
 * Sends one settled decision back to arbitration, then opens it.
 *
 * @param client The cache the surfaces read.
 * @param decisionId The settled decision the block names.
 */
async function correct(client: QueryClient, decisionId: string): Promise<void> {
  const decision = client
    .getQueryData<Decisions>(["/api/v1/decisions/"])
    ?.settled.find((settled) => settled.id === decisionId);
  if (decision === undefined) return;
  if (!correctable(decision)) return void toast?.show({ message: i18next.t("verbs.decision.correctRefused.gone") });
  const address = decision.settledBy === "engine"
    ? stagedMediaAddress(decision.mediaId as string, "enqueue")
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
    await client.refetchQueries({ queryKey: ["/api/v1/decisions/"] });
    // ON THE FOLDER THE SERVER ANSWERED: a filed medium's decision moved to its library folder, and the one it
    // was settled on names nothing any more.
    const { folder } = answered as { folder?: unknown };
    screens.resolution(typeof folder === "string" ? folder : decision.folder);
  } catch (error) {
    toast?.show({ message: refusalSentence(error) });
  }
}

/**
 * Declares « Corriger » to the tap registry.
 *
 * @param client The cache the surfaces read.
 */
export function installCorrectVerb(client: QueryClient): void {
  registerVerb("decision-correct", (decisionId) => correct(client, decisionId));
}
