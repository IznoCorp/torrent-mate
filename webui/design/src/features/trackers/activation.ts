// Whether a tracker is on, and what a tap on its switch files.
//
// OFF IS `disabled`, NOT THE SETTING ALONE: a failure the engine switched a
// tracker off for leaves `tracker.providers.<name>.enabled` as the operator wrote
// it, so the answer reads `enabled: true` beside `disabled.by: failure`.
import type { Tracker } from "./queries";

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
 * What a tap on a tracker's switch files.
 *
 * OFF BY A FAILURE, the tap asks « on » even over a setting already reading on —
 * that write is what the engine answers (or refuses) — and a second tap takes
 * the ask back by filing the file's own value.
 *
 * @param tracker The tracker, or undefined while unread.
 * @param pending The edit waiting for its setting, if any.
 * @returns The edit to file.
 */
export function switchEdit(tracker: Tracker | undefined, pending: { value: unknown } | undefined): SwitchEdit {
  if (tracker?.disabled?.by === "failure") {
    return pending?.value === true ? { value: tracker.enabled, kept: false } : { value: true, kept: true };
  }
  const on = pending === undefined ? tracker !== undefined && isOn(tracker) : pending.value === true;
  return { value: !on, kept: false };
}
