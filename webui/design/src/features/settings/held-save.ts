// What an edit does to a save that waits for the network: the save carries what the screen shows.
//
// THE SAVE WAS ASKED, and its write is on this device: a setting it carries that is changed again is changed in it,
// and one put back is taken out of it — « Envoyer maintenant » sent « off » for a switch the screen showed on (played
// on dev, 2026-12-26). A write being sent has left: nothing changes in it, and the edit waits for the next save.
import { useEffect } from "react";
import { changeHeldEdit, heldFileWrites, sharedQueryClient, useHeldWrites } from "../../lib/query-client";
import { store } from "../../lib/store-access";
import { settingIdentifier } from "./catalog";
import { heldSettings, settingsQuery } from "./queries";
import { SETTINGS_STATE } from "./state";
import type { SentWrite } from "./types";

// ONE CHANGE AT A TIME, in the order the edits were made.
let followed: Promise<unknown> = Promise.resolve();

/**
 * Whether a save that waits for the network carries a setting.
 *
 * @param identifier `<file>:<key>`.
 * @returns True when it does and no save is under way.
 */
export function saveWaitsWith(identifier: string): boolean {
  return SETTINGS_STATE.saving === null
    && SETTINGS_STATE.sent.get(identifier.split(":")[0])?.values.has(identifier) === true;
}

/**
 * Changes a setting in the save that waits, or takes it back out of it.
 *
 * @param identifier `<file>:<key>`.
 * @param wanted The value it takes; undefined takes it back.
 * @returns False when the write that carries it has left meanwhile.
 */
export function followHeldSave(identifier: string, wanted?: { value: unknown }): Promise<boolean> {
  const mine = followed.then(() => follow(identifier, wanted));
  followed = mine.catch(() => undefined);
  return mine;
}

/**
 * The edits already followed into the save that waits.
 *
 * @returns When none is on its way.
 */
export function heldSaveFollowed(): Promise<unknown> {
  return followed;
}

/**
 * One change of the save that waits.
 *
 * @param identifier `<file>:<key>`.
 * @param wanted The value it takes; undefined takes it back.
 * @returns False when the write that carries it has left meanwhile.
 */
async function follow(identifier: string, wanted?: { value: unknown }): Promise<boolean> {
  const separator = identifier.indexOf(":");
  const file = identifier.slice(0, separator);
  const before = SETTINGS_STATE.modifs.get(identifier);
  if (!await changeHeldEdit(file, identifier.slice(separator + 1), wanted)) return false;
  const carried = SETTINGS_STATE.sent.get(file)?.values;
  if (wanted !== undefined) carried?.set(identifier, wanted.value);
  else {
    carried?.delete(identifier);
    if (carried?.size === 0) SETTINGS_STATE.sent.delete(file);
    if (SETTINGS_STATE.modifs.get(identifier) === before) SETTINGS_STATE.modifs.delete(identifier);
    // A WRITE WHOSE ANSWER WAS LOST MAY HAVE BEEN TAKEN: the file's value is asked again, never assumed.
    void sharedQueryClient?.invalidateQueries({ queryKey: settingsQuery.queryKey });
  }
  store.touch();
  return true;
}

// WHAT AN EARLIER DOCUMENT LEFT WAITING, by file, once shown here; null until the outbox was asked.
let foundWaiting: Map<string, SentWrite> | null = null;

/**
 * Shows again the saves that wait for the network from before the page was reloaded.
 *
 * THE WRITE OUTLIVES THE DOCUMENT AND THE EDITS DID NOT: the row read the file's old value until the write left. Its
 * settings are pending edits again, on their way, exactly as they stood before the reload. Asked ONCE, of a catalogue
 * read; after that it only takes back what no longer waits, for a write that left while it was being asked.
 */
export async function showWaitingSaves(): Promise<void> {
  const listed = new Set(heldSettings().map(settingIdentifier));
  if (listed.size === 0) return;
  const writes = await heldFileWrites();
  let moved = false;
  if (foundWaiting === null) {
    foundWaiting = new Map();
    for (const { file, digest, edits } of writes) {
      // THIS DOCUMENT'S OWN SAVE is already drawn.
      if (SETTINGS_STATE.sent.has(file) && !foundWaiting.has(file)) continue;
      const write: SentWrite = foundWaiting.get(file) ?? { digest, values: new Map() };
      for (const [key, value] of Object.entries(edits)) {
        const identifier = `${file}:${key}`;
        // A SCREEN'S OWN SETTING (the ranking) is no row of the catalogue: that screen says it waits.
        if (!listed.has(identifier)) continue;
        write.values.set(identifier, value);
        SETTINGS_STATE.modifs.set(identifier, value);
        // THE VALUE IT WAS MADE OVER IS NOT KEPT with the write: nothing says who changed the file since.
        SETTINGS_STATE.bases.delete(identifier);
      }
      if (write.values.size === 0) continue;
      foundWaiting.set(file, write);
      SETTINGS_STATE.sent.set(file, write);
      SETTINGS_STATE.digests.set(file, digest);
      moved = true;
    }
  }
  for (const [file, write] of foundWaiting) {
    if (writes.some((one) => one.file === file)) continue;
    foundWaiting.delete(file);
    if (SETTINGS_STATE.sent.get(file) !== write) continue;
    SETTINGS_STATE.sent.delete(file);
    for (const [identifier, value] of write.values) {
      if (SETTINGS_STATE.modifs.get(identifier) === value) SETTINGS_STATE.modifs.delete(identifier);
    }
    moved = true;
  }
  if (moved) store.touch();
}

/**
 * Has a page that draws settings show the saves that wait.
 *
 * @param read Whether the catalogue is read.
 */
export function useWaitingSaves(read: boolean): void {
  const waiting = useHeldWrites();
  useEffect(() => {
    if (read) void showWaitingSaves();
  }, [read, waiting]);
}
