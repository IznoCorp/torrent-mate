// « Accès pour un assistant » — what is sent to the server: a new access, and an access revoked.
//
// A CREATION IS SENT NOW OR NOT AT ALL, never through the outbox: its answer carries the key, shown once and held
// nowhere but on the page that asked — no cache, no storage.
//
// REVOKING IS A REGISTERED VERB (`access-revoke`, the access's id), like every destructive gesture: the tap opens a
// confirmation that NAMES the access and sends nothing, and only the confirmation calls the operation.
import i18next from "i18next";

import { send, sharedQueryClient } from "../../lib/query-client";
import { ACCESSES_KEY } from "../../lib/query-keys";
import { refusalWords } from "../../lib/refusal";
import { dialog, toast } from "../../lib/shell-doors";
import { registerVerb } from "../../lib/verbs";
import type { components } from "../../contract/types";

export type Access = components["schemas"]["AssistantAccess"];
export type Accesses = { enabled: boolean; path: string; accesses: Access[] };

/** The words under Profil's « Accès pour un assistant ». */
export const WORDS = "screens.accountPage.assistant";

/** The lifetimes offered, in days; the server refuses any other. */
export const LIFETIMES = [7, 30, 90, 365] as const;

/** What a creation answered: the key, or the problem, or nothing at all. */
export type Created = { key: string } | { problem: unknown };

/**
 * Asks the server for a new access.
 *
 * @param body Its name, reach and lifetime in days.
 * @returns The key once made; else the problem the server answered, undefined when it did not answer.
 */
export async function createAccess(body: { name: string; reach: Access["reach"]; days: number }): Promise<Created> {
  const answer = await globalThis.fetch("/api/v1/auth/assistant-accesses", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }).catch(() => null);
  if (answer === null) return { problem: undefined };
  const said = (await answer.json().catch(() => null)) as { key?: string } | null;
  if (!answer.ok || !said?.key) return { problem: { ...(said ?? {}), status: answer.status } };
  await sharedQueryClient?.invalidateQueries({ queryKey: ACCESSES_KEY });
  return { key: said.key };
}

/**
 * Revokes one access on the server, the outcome said.
 *
 * @param id The access's id.
 */
async function revoke(id: number): Promise<void> {
  try {
    await send("DELETE", `/api/v1/auth/assistant-accesses/${id}`);
    toast?.show({ message: i18next.t(`${WORDS}.revoked`) });
  } catch (refused) {
    toast?.show({ message: refusalWords(refused, `${WORDS}.revokeRefused`) });
  }
  await sharedQueryClient?.invalidateQueries({ queryKey: ACCESSES_KEY });
}

/**
 * Opens the confirmation that names the access; one the list no longer holds opens nothing.
 *
 * @param id The access's id.
 */
export function openRevokeConfirm(id: number): void {
  const listed = sharedQueryClient?.getQueryData<Accesses>(ACCESSES_KEY);
  const access = listed?.accesses.find((one) => one.id === id);
  if (access === undefined) return;
  const t = i18next.t.bind(i18next);
  dialog?.open({
    heading: t(`${WORDS}.confirm.heading`),
    body: [
      { type: "paragraph", runs: [{ text: t(`${WORDS}.confirm.named`) }, { text: access.name, strong: true }] },
      { type: "paragraph", runs: [{ text: t(`${WORDS}.confirm.body`) }] },
    ],
    actions: [
      { text: t(`${WORDS}.confirm.confirm`), tone: "danger", run: () => void revoke(id) },
      { text: t(`${WORDS}.confirm.cancel`), tone: "ghost", dismiss: true },
    ],
  });
}

registerVerb("access-revoke", (value) => {
  const id = Number(value);
  if (Number.isInteger(id)) openRevokeConfirm(id);
});
