// Which scheduled job shown « actif » does not run, the schedules being stopped as a whole.
//
// THE ENGINE'S OWN RULE: a job fires when its own switch is on AND `schedules.enabled` is. Système reads the
// scheduler and says each job « désactivé · arrêté par la configuration » under a master switched off, while the
// rubric showed each job's own switch « actif » beside its hour (the rehearsal's screen reading, finding 10).
// DOIT-2 asks the screen to say what does not happen, and why — as a provider without its key says it.
import { valueShown } from "./catalog";
import type { Setting } from "./types";

/** The switch every scheduled job runs under. */
export const MASTER_KEY = "schedules.enabled";
/** A scheduled job's own switch. */
const JOB_SWITCH = /^schedules\.jobs\.[^.]+\.enabled$/;

/**
 * Whether a setting shows a job as one that runs while the schedules are stopped as a whole.
 *
 * Args:
 *     setting: The setting the row shows.
 *     settings: Every setting, flat, to find the master switch — in whichever file holds it.
 *     pending: The edits made and not yet written, keyed by identifier.
 *
 * Returns:
 *     True for a job's own switch shown on under a master shown off; false for anything else, a job
 *     shown off, and a catalogue that holds no master.
 */
export function stoppedByMaster(
  setting: Setting,
  settings: readonly Setting[],
  pending: ReadonlyMap<string, unknown>,
): boolean {
  if (!JOB_SWITCH.test(setting.key) || valueShown(setting, pending) !== true) return false;
  const master = settings.find((one) => one.key === MASTER_KEY);
  return master !== undefined && valueShown(master, pending) === false;
}
