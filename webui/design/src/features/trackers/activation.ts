// Whether a tracker is on, and what a tap on its switch files.
//
// OFF IS `disabled`, NOT THE SETTING ALONE: a failure the engine switched a
// tracker off for leaves `tracker.providers.<name>.enabled` as the operator wrote
// it, so the answer reads `enabled: true` beside `disabled.by: failure`.
import i18next from "i18next";
import { savedFile } from "../../lib/setting-files";
import type { Setting, Tracker } from "./queries";

/**
 * The key one tracker's activation is kept under, in whichever file holds it.
 *
 * @param tracker The tracker's configured name.
 * @returns The setting's key.
 */
export function activationKey(tracker: string): string {
  return `tracker.providers.${tracker}.enabled`;
}

/**
 * The setting one tracker's activation is kept under, as the catalogue serves it.
 *
 * THE FILE IS THE CATALOGUE'S, never assumed: an environment whose `local.json5`
 * holds the tracker serves the setting under that file, and an edit filed under
 * another file's name is filed for a setting that does not exist.
 *
 * @param tracker The tracker's configured name.
 * @param settings The catalogue's settings, or undefined while unread.
 * @returns The setting, or undefined while the catalogue is unread or holds none.
 */
export function activationOf(tracker: string, settings: readonly Setting[] | undefined): Setting | undefined {
  const key = activationKey(tracker);
  return settings?.find((one) => one.key === key);
}

/**
 * The identity a tap on a tracker's switch files its edit under — the one Réglages draws.
 *
 * A SWITCH IS OFFERED ONLY WHERE A SAVE CAN WRITE IT: a setting the local
 * override holds is edited by hand, so there is no identity to file under and
 * the row offers no switch (a control is absent or it acts).
 *
 * @param tracker The tracker's configured name.
 * @param settings The catalogue's settings, or undefined while unread.
 * @returns The setting's identity, `<file>:<key>`, or null when no save writes it.
 */
export function activationSetting(tracker: string, settings: readonly Setting[] | undefined): string | null {
  const setting = activationOf(tracker, settings);
  return setting === undefined || !savedFile(setting.file) ? null : `${setting.file}:${setting.key}`;
}

/** One edit of a tracker's activation setting, as the pending edits' door takes it. */
export type SwitchEdit = {
  /** The value filed. */
  value: unknown;
  /** Whether the edit stays pending although the file already reads that value. */
  kept: boolean;
};

/**
 * Whether a tracker is on: its setting reads on and nothing switched it off.
 *
 * @param tracker The tracker, as its own answer carries it.
 * @returns True while it is on.
 */
export function isOn(tracker: Tracker): boolean {
  return tracker.enabled && tracker.disabled === null;
}

/**
 * The value a save wrote for a tracker's activation that the server has not loaded yet.
 *
 * SAVED IS NOT RUNNING: the answer's `enabled` is the configuration the server runs, the catalogue's value the
 * file's. Between a save and the restart they differ, and a switch drawn from the running one alone went back to
 * « on » once « off » was saved, as if the save had not been taken (played on dev, 2026-12-26).
 *
 * @param tracker The tracker, as its own answer carries it.
 * @param setting Its activation setting as the catalogue serves it, or undefined while unread.
 * @returns The saved value while a restart is what it waits for, else null.
 */
export function savedAwaitingRestart(tracker: Tracker, setting: Setting | undefined): boolean | null {
  return typeof setting?.raw === "boolean" && setting.raw !== tracker.enabled ? setting.raw : null;
}

/**
 * The sentence saying a saved activation waits for the restart.
 *
 * @param saved The saved value, or null when nothing waits.
 * @returns The sentence, or null.
 */
export function awaitingRestartWords(saved: boolean | null): string | null {
  return saved === null ? null : i18next.t(`screens.trackers.${saved ? "savedOn" : "savedOff"}`);
}

/**
 * What a tap on a tracker's switch files.
 *
 * FROM THE FILE'S VALUE once a save wrote one the server has not loaded: the tap undoes what was saved, instead of
 * filing the value the file already holds, which files nothing.
 *
 * OFF BY A FAILURE, the tap asks « on » even over a setting already reading on —
 * that write is what the engine answers (or refuses) — and a second tap takes
 * the ask back by filing the file's own value.
 *
 * @param tracker The tracker, or undefined while unread.
 * @param pending The edit waiting for its setting, if any.
 * @param setting The activation setting as the catalogue serves it, or undefined while unread.
 * @returns The edit to file.
 */
export function switchEdit(
  tracker: Tracker | undefined, pending: { value: unknown } | undefined, setting?: Setting,
): SwitchEdit {
  const saved = tracker === undefined ? null : savedAwaitingRestart(tracker, setting);
  if (saved !== null) return { value: pending === undefined ? !saved : pending.value !== true, kept: false };
  if (tracker?.disabled?.by === "failure") {
    return pending?.value === true ? { value: tracker.enabled, kept: false } : { value: true, kept: true };
  }
  const on = pending === undefined ? tracker !== undefined && isOn(tracker) : pending.value === true;
  return { value: !on, kept: false };
}
