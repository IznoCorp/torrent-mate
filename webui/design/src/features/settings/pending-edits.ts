// A setting's PENDING edit — what a field draws, and how a tap files one.
//
// Nothing is written until the save bar is used: a change is PENDING, marked on
// its row, counted in the bar, and filed here. The map it is filed in is still
// the engine's `SETTINGS_STATE.modifs`, read through the published reference
// until that object has a home of its own; what a field DRAWS and what a tap
// FILES are this feature's.
import i18next from "i18next";
import { onPanelLeft } from "../../lib/panel-opening";
import { store } from "../../lib/store-access";
import { settingIdentifier } from "./catalog";
import { followHeldSave, saveWaitsWith } from "./held-save";
import { heldDigest, heldSettings } from "./queries";
import { dropRefusal, sayRefusal } from "./refusal-toast";
import type { Setting } from "./types";
import { SETTINGS_STATE } from "./state";

/**
 * The value a setting holds here: its pending edit, or the file's.
 *
 * The pending edit when there is one, the file's `brut` otherwise — never `.v`,
 * the pre-formatted display string. A panel that drew `.brut` alone would show
 * a list one has just shortened at its old length, and the removal would look
 * like it did nothing.
 *
 * Args:
 *     setting: The setting the field edits.
 *
 * Returns:
 *     The value to draw.
 */
export function rawValue(setting: Setting): unknown {
  const pending = SETTINGS_STATE.modifs;
  const identifier = settingIdentifier(setting);
  return pending.has(identifier) ? pending.get(identifier) : setting.raw;
}

/**
 * The value the field of a setting's PANEL draws: what was changed in it and not validated, else `rawValue`.
 *
 * Args:
 *     setting: The setting the field edits.
 *
 * Returns:
 *     The value to draw.
 */
export function drawnValue(setting: Setting): unknown {
  const draft = SETTINGS_STATE.draft;
  return draft !== null && draft.identifier === settingIdentifier(setting) ? draft.value : rawValue(setting);
}

/**
 * Keeps what a switch or a list was changed to in its panel, until « Valider » files it.
 *
 * ONLY « VALIDER » FILES. A switch and a list filed on the tap that changed them, a typed text on the blur « Fermer »
 * caused: a value nobody validated was pending, and written at the next save (played on dev, 2026-12-26).
 *
 * Args:
 *     identifier: The setting's `<file>:<key>`.
 *     value: The value changed to; the one the setting already holds here is no change.
 */
export function draftSetting(identifier: string, value: unknown): void {
  const setting = heldSettings().find((one) => settingIdentifier(one) === identifier);
  if (setting === undefined) return;
  const held = SETTINGS_STATE.draft;
  // THE VERSION OF THE FIRST CHANGE, as a file's first pending edit keeps its own (`changeSetting`).
  const digest = held?.identifier === identifier ? held.digest : heldDigest(setting.file);
  const base = held?.identifier === identifier ? held.base : setting.raw;
  SETTINGS_STATE.draft = sameValue(value, rawValue(setting)) ? null : { identifier, value, digest, base };
}

/**
 * Files what the panel's switch or list was changed to, as « Valider » asks.
 *
 * Args:
 *     identifier: The setting's `<file>:<key>`.
 *
 * Returns:
 *     True when there was a change to file.
 */
export function fileDraft(identifier: string): boolean {
  const draft = SETTINGS_STATE.draft;
  if (draft?.identifier !== identifier) return false;
  SETTINGS_STATE.draft = null;
  changeSetting(identifier, draft.value, false, draft);
  return true;
}

// A PANEL LEFT DROPS WHAT WAS NOT VALIDATED IN IT, whichever way it is left: « Fermer », a tap outside, Back, another
// panel.
onPanelLeft(() => {
  SETTINGS_STATE.adding = null;
  SETTINGS_STATE.draft = null;
  dropRefusal();
});

/**
 * Whether two setting values are the same value.
 *
 * Args:
 *     first: One value.
 *     second: The other.
 *
 * Returns:
 *     True when they are equal — lists compared by content.
 */
export function sameValue(first: unknown, second: unknown): boolean {
  return Array.isArray(first) || Array.isArray(second)
    ? JSON.stringify(first) === JSON.stringify(second)
    : first === second;
}

/**
 * The pending edits of settings another writer changed since they were made: each with the value now in place.
 *
 * THE SAVE WOULD WRITE OVER IT, so it is said wherever the edit is: never a silent overwrite.
 *
 * Returns:
 *     One entry per such setting.
 */
export function changedElsewhere(): Setting[] {
  const { modifs, bases } = SETTINGS_STATE;
  if (bases.size === 0 || modifs.size === 0) return [];
  return heldSettings().filter((setting) => {
    const identifier = settingIdentifier(setting);
    return modifs.has(identifier) && bases.has(identifier)
      && !sameValue(setting.raw, bases.get(identifier)) && !sameValue(setting.raw, modifs.get(identifier));
  });
}

/**
 * Adds the value typed in a list setting's new row at the end of the list its panel draws; « Valider » files it.
 *
 * AN EMPTY ROW IS NOT A VALUE: nothing is added for it, and the row stays open. A list of numbers takes a number:
 * the list as drawn says what it holds, and once the person has emptied it, the list the file holds does. A list
 * empty in the file too names no kind (the catalogue types a list, not its items), and takes the text as typed.
 * A VALUE THE LIST ALREADY HOLDS IS NOT ADDED TWICE: it is said, and the row stays open for another. So is a
 * value that is none of those the catalogue says the list can hold.
 *
 * Args:
 *     identifier: The list setting's `<file>:<key>`.
 *     text: What the row holds.
 *
 * Returns:
 *     True when a value was added.
 */
export function addListItem(identifier: string, text: string): boolean {
  const setting = heldSettings().find((one) => settingIdentifier(one) === identifier);
  const typed = text.trim();
  if (setting === undefined || typed === "") return false;
  const drawn = drawnValue(setting);
  const items = Array.isArray(drawn) ? [...(drawn as unknown[])] : [];
  const witness = items.length > 0 ? items : Array.isArray(setting.raw) ? (setting.raw as unknown[]) : [];
  const numeric = witness.length > 0 && witness.every((item) => typeof item === "number") && !Number.isNaN(Number(typed));
  // A LIST THAT NAMES ITS VALUES TAKES NO OTHER (the catalogue's `choices`): the save would refuse the name, and
  // « pasuntracker » read as a tracker forbidden. Taken as the configuration writes it, whatever the case typed.
  const choice = setting.choices?.find((one) => one.toLowerCase() === typed.toLowerCase());
  if (setting.choices !== undefined && choice === undefined) {
    sayRefusal(identifier, setting.choices.length === 0
      ? i18next.t("settings.field.noChoice", { value: typed })
      : i18next.t("settings.field.notAChoice", { value: typed, choices: setting.choices.join(", ") }));
    return false;
  }
  const added = choice ?? (numeric ? Number(typed) : typed);
  if (items.some((item) => String(item) === String(added))) {
    sayRefusal(identifier, i18next.t("settings.field.alreadyInList", { value: String(added) }));
    return false;
  }
  dropRefusal();
  SETTINGS_STATE.adding = null;
  SETTINGS_STATE.rowsTaken += 1;
  draftSetting(identifier, [...items, added]);
  return true;
}

/**
 * Files a pending edit, and has the interface draw it.
 *
 * A value equal to the file's is not a pending change: it is no change, and
 * leaving it in the map would make the save bar name a file it would write
 * identically — unless the caller asks it kept: the engine may hold a setting
 * off that the file reads on, and writing the same value is how it is asked back.
 *
 * Args:
 *     identifier: `<file>:<key>`, as the row and the address spell it.
 *     value: The value to file.
 *     kept: Whether the edit stays pending although the file reads that value.
 *     over: The version of the file the value was chosen over, and the value it held then; the ones read now when
 *         left out.
 */
export function changeSetting(
  identifier: string, value: unknown, kept = false, over?: { digest: string; base: unknown },
): void {
  const setting = heldSettings().find((one) => settingIdentifier(one) === identifier);
  if (setting === undefined) return;
  const pending = SETTINGS_STATE.modifs;
  // THE VERSION THE EDIT WAS MADE ON, kept from a file's FIRST pending edit: a
  // read that lands meanwhile moves what is shown, never what the save compares
  // against, or another operator's write would be overwritten unseen.
  if (![...pending.keys()].some((one) => one.startsWith(`${setting.file}:`))) {
    SETTINGS_STATE.digests.set(setting.file, over?.digest ?? heldDigest(setting.file));
  }
  if (!pending.has(identifier)) SETTINGS_STATE.bases.set(identifier, over === undefined ? setting.raw : over.base);
  SETTINGS_STATE.refused.delete(identifier);
  SETTINGS_STATE.refused.delete(`${setting.file}:`);
  // WHILE A WRITE CARRIES THIS SETTING, the file's value is a change: it undoes what is on its way.
  const underway = SETTINGS_STATE.sent.get(setting.file)?.values.has(identifier) === true;
  const undone = !kept && sameValue(value, setting.raw);
  if (undone && !underway) pending.delete(identifier);
  else pending.set(identifier, value);
  // THE SAVE THAT WAITS CARRIES WHAT THE SCREEN SHOWS: the new value, or nothing of a setting put back.
  if (saveWaitsWith(identifier)) void followHeldSave(identifier, undone ? undefined : { value });
  store.touch();
}
