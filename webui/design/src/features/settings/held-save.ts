// What an edit does to a save that waits for the network: the save carries what the screen shows.
//
// THE SAVE WAS ASKED, and its write is on this device: a setting it carries that is changed again is changed in it,
// and one put back is taken out of it — « Envoyer maintenant » sent « off » for a switch the screen showed on (played
// on dev, 2026-12-26). A write being sent has left: nothing changes in it, and the edit waits for the next save.
import { changeHeldEdit, sharedQueryClient } from "../../lib/query-client";
import { store } from "../../lib/store-access";
import { settingsQuery } from "./queries";
import { SETTINGS_STATE } from "./state";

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
