// What a medium of the library is corrected from, and the one read that shows it.
//
// WHATEVER WAS RECORDED OF IT: a filing of an earlier version, or a folder put there by hand, has no decision, and its
// sheet told the reader to correct an identification it offered no way to. The read names the folders and the files
// that would leave them; what the choice sends back is the state it showed (`seen`), so nothing moves unshown.
import type { QueryClient } from "@tanstack/react-query";
import i18next from "i18next";
import type { Schemas } from "./contract-schemas";
import { read } from "./query-client";
import { refusalCode } from "./refusal";

/** What is shown before the choice. */
export type FolderIdentity = Schemas["FolderIdentity"];

/** What a correction is asked of: a sheet's medium, a folder no id names, or a filed medium's decision. */
export type IdentityTarget =
  | { ref: Schemas["MediaRef"]; kind: FolderIdentity["kind"] }
  | { folder: string }
  | { decisionId: string };

/** The address of the read and of the act. */
export const IDENTITY_ADDRESS = "/api/v1/library/identity";

/** The refusal of a decision whose medium is not in the library: it is a staged one's, answered as such. */
const NOT_FILED = "decision.medium_gone";

/** The refusal of a folder that is no medium's on a library disk. */
const NO_LIBRARY_FOLDER = "request.invalid";

/**
 * One name for a target, for a cache and for an act.
 *
 * @param target The target.
 * @returns It.
 */
export function identityName(target: IdentityTarget): string {
  if ("folder" in target) return `folder:${target.folder}`;
  return "decisionId" in target ? `decision:${target.decisionId}`
    : `${target.kind}:${target.ref.provider}:${target.ref.providerId}`;
}

/**
 * The read of what a correction starts from, the providers searched with it.
 *
 * @param target What is corrected; null reads nothing.
 * @returns The query's definition.
 */
export function identityQuery(target: IdentityTarget | null) {
  return {
    queryKey: [IDENTITY_ADDRESS, target === null ? "" : identityName(target)],
    queryFn: () => {
      const asked: Record<string, string> = target === null ? {}
        : "ref" in target ? { ...target.ref, kind: target.kind } : target;
      return read<FolderIdentity>(IDENTITY_ADDRESS, new URLSearchParams({ ...asked, search: "1" }));
    },
    enabled: target !== null,
    // READ AGAIN AT EACH OPENING, never under the choice: `seen` is the state it was shown.
    staleTime: 0,
    retry: false,
  };
}

/** What the page holds of a target: what was shown, « staged » for no library medium, or nothing read. */
export type Shown = FolderIdentity | "staged" | undefined;

/**
 * What was shown of a target.
 *
 * @param queryClient The cache.
 * @param target The target.
 * @returns It.
 */
export function shownIdentity(queryClient: QueryClient, target: IdentityTarget): Shown {
  const state = queryClient.getQueryState<FolderIdentity>(identityQuery(target).queryKey);
  return state?.data ?? (isStaged(state?.error) ? "staged" : undefined);
}

/**
 * Whether a refused read says that the decision's medium is a staged one's.
 *
 * @param failure What the read answered.
 * @returns True when it does.
 */
export function isStaged(failure: unknown): boolean {
  return failure != null && refusalCode(failure) === NOT_FILED;
}

/**
 * Whether a refused read says that the folder asked about is none of the library's: a staged one, or no medium's.
 *
 * @param failure What the read answered.
 * @returns True when it does.
 */
export function isNoLibraryFolder(failure: unknown): boolean {
  return failure != null && refusalCode(failure) === NO_LIBRARY_FOLDER;
}

/**
 * Whether a correction waits its turn behind what is at work, whichever way its answer came.
 *
 * @param answer What the server answered.
 * @returns True when the scrape it asks does not start now.
 */
export function waitsItsTurn(answer: unknown): boolean {
  return (answer as { queued?: unknown } | null | undefined)?.queued === true;
}

/**
 * What a correction that reached some of the folders only says, whichever way its answer came: at the tap, or for a
 * choice sent once its page was left. « Identifié » would hide the folder that is as it was.
 *
 * @param answer What the server answered.
 * @returns The sentence; null when every folder shown is being corrected.
 */
export function partlyCorrected(answer: unknown): string | null {
  const { corrected, folders } = (answer ?? {}) as { corrected?: number; folders?: number };
  if (corrected === undefined || folders === undefined || corrected >= folders) return null;
  return i18next.t("verbs.decision.partlyCorrected", { count: corrected, folders });
}
