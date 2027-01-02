// What Configuration asks the server for.
//
// TWO READS. The settings themselves, and which secrets exist — a secret's
// VALUE is never read back, and the layer answers only which keys there are and
// whether each is defined.
import { useQuery } from "@tanstack/react-query";
import { HELD, read, send, sharedQueryClient } from "../../lib/query-client";
import { useRights } from "../../lib/account";
import type { operations } from "../../contract/types";
import { digestOf, flattenSettings } from "./catalog";
import { SETTINGS_STATE, fileStem } from "./state";
import type { Secret, Setting, SettingsTopic } from "./types";
import { SECRETS_KEY, SETTINGS_KEY, SETTINGS_STATUS_KEY } from "../../lib/query-keys";

/**
 * The settings, by topic, as a query DEFINITION.
 *
 * A DEFINITION AND NOT ONLY A HOOK: the page subscribes, and the setting PANEL
 * is produced from a click — and from a cold load at `?panel=setting:<id>`,
 * where no page has mounted. One definition, so the two cannot drift into two
 * shapes of one answer (§13).
 */
export const settingsQuery = {
  queryKey: SETTINGS_KEY,
  right: ["configuration.view", "trackers.view", "system.view"] as const,
  queryFn: async () =>
    read<SettingsTopic[]>("/api/v1/config/schema"),
};

/** The settings, by topic. */
export function useSettings() {
  return useQuery(settingsQuery);
}

/**
 * The digest the cache holds for one file, for a caller that is not a component.
 *
 * @param file The file.
 * @returns The digest; empty when the catalogue has not been read.
 */
export function heldDigest(file: string): string {
  return digestOf(sharedQueryClient?.getQueryData<SettingsTopic[]>(settingsQuery.queryKey) ?? [], file);
}

/**
 * Every setting the cache holds, flattened out of its rubric.
 *
 * For a caller that is not a component — a verb answering a tap on a field the
 * panel has already drawn, so the catalogue it asks for is in the cache.
 *
 * @returns One entry per setting, empty while the catalogue has not been read.
 */
export function heldSettings(): Setting[] {
  return flattenSettings(sharedQueryClient?.getQueryData<SettingsTopic[]>(settingsQuery.queryKey) ?? []);
}

/** Which secrets exist, and whether each is defined — as a definition. */
export const secretsQuery = {
  queryKey: SECRETS_KEY,
  right: "configuration.view" as const,
  queryFn: async () =>
    read<Secret[]>("/api/v1/config/secrets"),
};

/** Which secrets exist, and whether each is defined. */
export function useSecrets() {
  return useQuery(secretsQuery);
}

/** What the layer says about the configuration itself, as a DEFINITION. */
export const configurationStatusQuery = {
  queryKey: SETTINGS_STATUS_KEY,
  queryFn: async () => (await read("/api/v1/config/status")) as ConfigurationStatus,
};

/** What the layer says about the configuration itself: the restart owed, for which files, and whether it can be asked. */
export type ConfigurationStatus =
  operations["readConfigurationStatus"]["responses"][200]["content"]["application/json"];

/**
 * Whether this instance may write, and whether a restart is owed.
 *
 * THE RESTART IS A FACT OF THE LAYER, never of the editor (B-343). It used to
 * be a boolean raised on the engine's `SETTINGS_STATE` after a save — an object
 * nothing re-renders — so the banner that reads it appeared at the next render
 * something else happened to cause, or never at all. Read as a query, it
 * re-renders every reader the moment the answer moves, which is the ordinary
 * shape every other banner here already has.
 *
 * @param enabled Whether to read at all.
 * @returns The query.
 */
export function useConfigurationStatus(enabled = true) {
  return useQuery({ ...configurationStatusQuery, enabled });
}

/**
 * The restart owed, as the frame's bar says it: read only by who could ask it (`configuration.write`), so a page
 * open to others asks nothing it would be refused.
 *
 * @returns The status while a restart is owed, else null.
 */
export function useRestartOwed(): ConfigurationStatus | null {
  const { data: status } = useConfigurationStatus(useRights().holds("configuration.write"));
  return status?.restartRequired === true ? status : null;
}

/**
 * Writes one secret's value, or clears it.
 *
 * A SECRET'S VALUE TRAVELS ONE WAY. The layer answers which keys exist and
 * whether each is defined, never what one holds, so this is the only direction
 * a value ever moves — and an EMPTY value is how a key is cleared, which is
 * what « Retirer la clé » asks for (B-335).
 *
 * Args:
 *     key: The secret's key.
 *     value: The new value, or the empty string to clear it.
 *
 * Returns:
 *     What the layer answered. NEVER HELD: with no answer from the network it throws, and the outbox
 *     keeps nothing — a secret does not sit in browser storage.
 */
export async function writeSecret(key: string, value: string) {
  return send<{ restartRequired: boolean }>(
    "PUT", "/api/v1/config/secrets", { [key]: value });
}

/** What the layer answers when a configuration file is written. */
export type WriteOutcome = { restartRequired: boolean; conflict: boolean };

/**
 * Writes some of one configuration file's settings, and says what came back.
 *
 * THE CONFLICT IS A FIELD OF THE ANSWER, not a status. The contract declares
 * `updateConfigurationFile` answering `{ restartRequired, conflict }` on 200:
 * « the file moved under the editor » is something the write SUCCEEDS in
 * telling, and nothing is written then.
 *
 * A WRITE TAKEN renews every version pinned on the one it was made over.
 *
 * Args:
 *     name: The file.
 *     edits: Each dotted key to write, and its value.
 *     digest: The digest the file was read at.
 *     query: The write's query string, if any.
 *
 * Returns:
 *     What the layer answered.
 */
export async function writeConfigurationFile(
  name: string,
  edits: Record<string, unknown>,
  digest: string,
  query = "",
): Promise<WriteOutcome | undefined | typeof HELD> {
  // `HELD` AND `undefined` ARE REAL ANSWERS AND NEITHER IS AN OUTCOME. Offline,
  // the outbox keeps the write and `send` answers the symbol; a 204 answers
  // nothing at all. In both cases the caller has nothing to draw a conflict
  // from and must not invent one, so they are passed through rather than
  // flattened — which is what lets it tell « the file moved » from « nobody has
  // answered yet ».
  const answered = await send<WriteOutcome>(
    "PUT", `/api/v1/config/files/${encodeURIComponent(name)}${query}`, { edits, digest });
  if (answered !== HELD && !answered?.conflict) await renewPins(name, digest);
  return answered;
}

/**
 * The digest a file holds now, read again from the server.
 *
 * @param name The file.
 * @returns The digest; empty when nothing here reads that file.
 */
async function digestNow(name: string): Promise<string> {
  await sharedQueryClient?.refetchQueries({ queryKey: settingsQuery.queryKey });
  const listed = heldDigest(fileStem(name));
  if (listed !== "") return listed;
  const queryKey = [`/api/v1/config/files/${name}`];
  await sharedQueryClient?.refetchQueries({ queryKey });
  return sharedQueryClient?.getQueryData<{ digest: string }>(queryKey)?.digest ?? "";
}

/**
 * The digest a file holds on the server, asked of the server itself: a write that
 * departs from the outbox may find nothing read yet.
 *
 * @param name The file.
 * @returns The digest.
 * @throws When the server cannot be asked.
 */
export async function digestOnServer(name: string): Promise<string> {
  const listed = digestOf(await settingsQuery.queryFn(), fileStem(name));
  return listed !== "" ? listed : (await read<{ digest: string }>(`/api/v1/config/files/${name}`)).digest;
}

/**
 * Moves the versions pinned on one a write of this interface was made over to the
 * version that write left. A pin on any other version stays: the file was moved by
 * someone else, and the save that carries it conflicts. A held write of the save
 * bar made over that version follows it too.
 *
 * @param name The file written.
 * @param over The digest the write was made over.
 * @param left The digest it left, when already known.
 */
export async function renewPins(name: string, over: string, left?: string): Promise<void> {
  const now = left ?? await digestNow(name);
  if (now === "") return;
  for (const [pinned, digest] of SETTINGS_STATE.digests) {
    if (digest === over && fileStem(pinned) === fileStem(name)) SETTINGS_STATE.digests.set(pinned, now);
  }
  const held = SETTINGS_STATE.sent.get(fileStem(name));
  if (held !== undefined && held.digest === over) held.digest = now;
}
