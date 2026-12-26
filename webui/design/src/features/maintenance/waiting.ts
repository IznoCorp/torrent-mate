// Why a command accepted by the server has not started yet, from what the machine holds now.
//
// « UNE AUTRE COMMANDE TIENT LE PIPELINE » WAS SAID OVER A FREE PIPELINE (dev, 2026-12-26): the sentence was one
// constant for every wait. The engine has two queues for a command (`service.py`): one that writes waits for the
// single writer's place, a pause included; one that writes nothing — a blank run, a read — takes one of two places
// beside it, and the pipeline's lock says nothing of it.
//
// A LOCK READ AS FREE IS NOT A FREE PLACE: it names a pipeline-lane request or a hand command, never a running tunnel,
// a resolved identification or a held library folder, and each of those stops a writing command too
// (`Supervisor._blocker`). With no holder named the command waits its turn, and no cause is given.
import i18next from "i18next";

import { commandName } from "../../lib/command-name";
import type { Schemas } from "../../lib/contract-schemas";

/** The locks' address, whose answer names what writes. */
const LOCKS = "/api/v1/maintenance/locks";

/** The locks' query key, the one Système reads them under. */
export const LOCKS_KEY = [LOCKS];

/** The locks' address, to read them. */
export const LOCKS_ADDRESS = LOCKS;

/**
 * Why a queued command waits.
 *
 * @param run The run: its uid, and whether it is a blank one.
 * @param writes Whether the command writes when run for real.
 * @param locks What the machine holds, or undefined while it is not read.
 * @returns The sentence; one that names no cause while none is known.
 */
export function waitingWords(
  run: { runUid: string; dryRun: boolean }, writes: boolean, locks: Schemas["Locks"] | undefined,
): string {
  const say = (key: string, facts?: Record<string, string>) => i18next.t(`panels.maintenance.waiting.${key}`, facts);
  if (run.dryRun || !writes) return say("place");
  if (locks === undefined) return say("turn");
  const lock = locks.pipelineLock;
  if (lock.held && !lock.stale && lock.runUid !== run.runUid) {
    return lock.holder === "maintenance" && lock.command !== null
      ? say("behindCommand", { command: commandName(lock.command) })
      : say("behind", { holder: say(`holder.${lock.holder ?? "unknown"}`) });
  }
  return say(locks.sentinels.pause ? "paused" : "turn");
}
