// Which decision an identity answers, and the one request that applies it.
//
// ITS OWN MODULE because the queue's is at its size ceiling, and only its acts call this.
import type { QueryClient } from "@tanstack/react-query";
import i18next from "i18next";
import type { Schemas } from "./contract-schemas";
import { IDENTITY_ADDRESS, identityName, shownIdentity, type IdentityTarget } from "./library-identity";
import { isRequestFailure, read } from "./query-client";

/** How an identity was reached: one the decision offered, or one a search found (`resolveDecision`'s `via`). */
type IdentityRoute = Schemas["DecisionRoute"];

/**
 * The identity a folder is answered with: the provider's id of the chosen medium.
 *
 * It is what `resolveDecision` applies; a title alone applies nothing (`continueStagedMedia` logs it
 * `choice_not_applied`). The title goes with it so that the settled decision can name a medium a search found,
 * which no candidate of the decision names.
 *
 * `kind` is said by a search result, which may be of the other kind than the folder: it is compared here and never
 * sent, since the server reads the kind off its own decision.
 */
export type Identity = { provider: string; providerId: number; via: IdentityRoute; title?: string; kind?: Schemas["PendingDecision"]["kind"] };

/** An association that cannot be, said in the interface's words: nothing was sent. */
export class NotAssociable extends Error {}

/**
 * The waiting decision of a FILED medium (« Corriger » on its library sheet): its folder left the staging, so no
 * staged medium names it and its acts are addressed by the decision itself. Its card is the one of its journey.
 */
export type FiledDecision = { decisionId: string; journeyId: string | null };

/** A medium of the library « Corriger » or « Identifier » opened, whatever was recorded of it. */
export type LibraryMedium = { identity: IdentityTarget };

/**
 * What an act of the arbitration is about: a staged medium by its id, a filed one by its decision or by what its sheet
 * names, or nothing known.
 */
export type Subject = string | FiledDecision | LibraryMedium | null;

/**
 * One name for a subject, for the acts that wait on it.
 *
 * @param subject The subject.
 * @returns It; empty where nothing is known.
 */
export function subjectName(subject: Subject): string {
  if (subject === null || typeof subject === "string") return subject ?? "";
  return "identity" in subject ? identityName(subject.identity) : subject.decisionId;
}

/** The key the decisions are cached under (the address, deliberately: `features/acquisition/decision-queries.ts`). */
export const DECISIONS_KEY = ["/api/v1/decisions/"];

/** The state of a decision whose folder a person left as it is, the contract's own token. */
const LEFT: Schemas["DecisionState"] = "dismissed";

/** The one send that answers a decision: its address, and the identity a resolve carries. */
export type Resolution = { address: string; body?: Identity & { seen?: string } };

/** What a send came to: « queued » is taken, its scrape waiting its turn; « unread » is a folder sent on without its identity, the decisions not read. */
export type Delivered = "resolved" | "queued" | "continued" | "held" | "unread" | { partly: string };

/** What is read of a decision that waits. */
type Waiting = { id: string; kind?: Schemas["PendingDecision"]["kind"] };

/** What the decisions read answers with, as the interface's own query shapes it. */
type DecisionsRead = { pending: Schemas["PendingDecision"][]; settled: Schemas["SettledDecision"][] };

/**
 * The decision a staged medium's identity answers: the one that waits on it, else the one left as it was.
 *
 * A FOLDER LEFT AS IT IS IS ANSWERED BY ITS OWN DECISION, which « Laisser tel quel » dismissed: the server takes
 * the folder up again with it. None was found there, and the identity was then dropped for a « continue ».
 *
 * THE CACHE IS ASKED FIRST, THEN THE SERVER: the decisions read is cached for good and refreshed by
 * events, so a cache that is empty, not loaded yet or behind holds no proof that none waits. Only the
 * server's answer says so; one that fails never says that none was waiting.
 *
 * @param queryClient The cache.
 * @param mediaId The staged medium.
 * @returns The decision, or undefined where none waits on the medium.
 */
async function decisionWaitingOn(
  queryClient: QueryClient,
  mediaId: string,
): Promise<Waiting | undefined> {
  const waiting = (answer: Partial<DecisionsRead> | undefined): Waiting | undefined =>
    answer?.pending?.find((decision) => decision.mediaId === mediaId) ??
    answer?.settled?.find((decision) => decision.mediaId === mediaId && decision.state === LEFT);
  const known = waiting(queryClient.getQueryData<DecisionsRead>(DECISIONS_KEY));
  if (known !== undefined) return known;
  return waiting(
    await queryClient.fetchQuery({
      queryKey: DECISIONS_KEY,
      queryFn: () => read<DecisionsRead>("/api/v1/decisions/"),
      staleTime: 0,
    }),
  );
}

/**
 * What a decision's resolve carries, when the medium chosen can be the folder's.
 *
 * A FILM ON A SHOW'S FOLDER APPLIES NOTHING: one provider number can name both (TVDB numbers its films and its shows
 * apart), so the server would take it for the show of that number. Said by its name, and nothing is sent.
 *
 * @param identity The identity the tap carried.
 * @param waiting The decision, where it is held.
 * @returns The body.
 * @throws NotAssociable When the folder holds the other kind, or the provider names no film by that number.
 */
function answerOf({ kind, ...body }: Identity, waiting: Waiting | undefined): Identity {
  const say = (key: string) => i18next.t(`verbs.acquisition.${key}`, { title: body.title });
  if (kind !== undefined && waiting?.kind !== undefined && kind !== waiting.kind)
    throw new NotAssociable(say(waiting.kind === "show" ? "folderHoldsShow" : "folderHoldsFilm"));
  if (kind === "movie" && body.provider !== "tmdb") throw new NotAssociable(say("filmWithoutTmdb"));
  return body;
}

/**
 * Whether the decisions held say that one waits on a staged medium.
 *
 * @param queryClient The cache.
 * @param subject The staged medium, a filed one's decision, or null where nothing names it.
 * @returns True when one does; false too where the cache holds none.
 */
export function decisionHeldWaits(queryClient: QueryClient, subject: Subject): boolean {
  const held = queryClient.getQueryData<Partial<DecisionsRead>>(DECISIONS_KEY);
  return subject !== null && (held?.pending ?? []).some((decision) =>
    typeof subject === "string" ? decision.mediaId === subject
      : "decisionId" in subject && decision.id === subject.decisionId);
}

/**
 * What applies the choice of a staged medium, when a decision waits on it and its identity is known.
 *
 * THE IDENTITY IS WHAT THE TAP CARRIED — a search result's ids, a candidate's provider and id — and
 * never a title looked up in the decision: two candidates can share a title.
 *
 * @param queryClient The cache.
 * @param mediaId The staged medium.
 * @param identity The identity the tap carried, if any.
 * @returns The resolve to send; undefined where no identity was carried or no decision waits, and the
 *   folder is then only continued. « unread » where no server answered: the folder is sent on too, which the
 *   outbox keeps while the network is down, and what is said is that the identity was not applied.
 * @throws The server's own refusal of the read: nothing is sent, and its reason is said.
 */
export async function resolutionOf(
  queryClient: QueryClient,
  mediaId: string,
  identity: Identity | undefined,
): Promise<Resolution | "unread" | undefined> {
  if (identity === undefined) return undefined;
  let waiting: Waiting | undefined;
  try {
    waiting = await decisionWaitingOn(queryClient, mediaId);
  } catch (failure) {
    if (isRequestFailure(failure)) throw failure;
    return "unread";
  }
  if (waiting === undefined) return undefined;
  return { address: `/api/v1/decisions/${encodeURIComponent(waiting.id)}/resolve`, body: answerOf(identity, waiting) };
}

/**
 * What answers a medium of the library: the identity chosen with the state its files were shown in, or the
 * dismissal of its decision, which leaves the medium as it was filed. There is no « continue »: nothing of it waits
 * in the staging area.
 *
 * NOTHING LEAVES WITHOUT THE FILES SHOWN: the choice moves them out of the folder. A decision whose medium the server
 * says is no library's is a staged one's, no card of which was found: its own resolve answers it.
 *
 * @param queryClient The cache, which holds what was shown.
 * @param filed The medium.
 * @param identity The identity the tap carried; none for « Laisser tel quel ».
 * @returns The send.
 * @throws NotAssociable When its files were not shown.
 */
export function filedAnswer(
  queryClient: QueryClient, filed: FiledDecision | LibraryMedium, identity: Identity | undefined,
): Resolution {
  const target = "identity" in filed ? filed.identity : { decisionId: filed.decisionId };
  const shown = shownIdentity(queryClient, target);
  if (identity !== undefined && typeof shown === "object")
    return { address: IDENTITY_ADDRESS, body: { ...target, ...answerOf(identity, { id: "", kind: shown.kind }), seen: shown.seen } };
  if (!("decisionId" in filed) || (identity !== undefined && shown === undefined))
    throw new NotAssociable(i18next.t("verbs.decision.filesUnseen"));
  const address = `/api/v1/decisions/${encodeURIComponent(filed.decisionId)}`;
  if (identity === undefined) return { address: `${address}/dismiss` };
  const held = queryClient.getQueryData<Partial<DecisionsRead>>(DECISIONS_KEY)?.pending;
  return { address: `${address}/resolve`, body: answerOf(identity, held?.find((one) => one.id === filed.decisionId)) };
}

/** The one send an act of the arbitration makes, and what it comes to once the server took it. */
export type Aim = { path: string; body: unknown; applied: Exclude<Delivered, "held" | "queued" | { partly: string }> };

/**
 * What an act of the arbitration sends.
 *
 * ADDRESSED BY THE STAGED MEDIUM its card served (row 106): a card no staged folder backs
 * has nothing to continue, and is put back as a refusal is. A FILED MEDIUM'S IS ADDRESSED BY ITS DECISION:
 * it has no staged folder, and refusing it here sent nothing and blamed the server.
 *
 * A TITLE APPLIES NOTHING: `continue` resumes the tunnel and logs the choice `choice_not_applied`,
 * so the scrape asked again. Where a decision waits and the tap carried the identity, THE DECISION
 * IS RESOLVED instead — the choice is written and the tunnel resumed from its scrape, in one verb.
 *
 * @param queryClient The cache.
 * @param subject What the act is about.
 * @param act What it answers: its outcome, the title chosen, the identity the tap carried.
 * @param continueAt The address that sends a staged medium on.
 * @returns The send.
 * @throws What refuses it before anything is sent.
 */
export async function aimOf(
  queryClient: QueryClient, subject: Subject, act: { outcome: string; choice?: string; identity?: Identity },
  continueAt: (mediaId: string) => string,
): Promise<Aim> {
  const { outcome, choice, identity } = act;
  if (subject === null || (typeof subject !== "string" && outcome === "resolved" && identity === undefined))
    throw new Error("no staged medium answers to that card");
  const resolution = typeof subject !== "string" ? filedAnswer(queryClient, subject, identity)
    : outcome === "resolved" ? await resolutionOf(queryClient, subject, identity) : undefined;
  if (resolution !== undefined && resolution !== "unread")
    return { path: resolution.address, body: resolution.body, applied: "resolved" };
  return {
    path: continueAt(subject as string),
    body: { outcome, ...(choice === undefined ? {} : { choice }) },
    applied: resolution === "unread" ? "unread" : "continued",
  };
}
