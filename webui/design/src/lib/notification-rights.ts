// WHICH NOTIFICATION TYPES AN ACCOUNT RECEIVES — the contract's `x-rights` on `NotificationType`, held equal to it
// by `notification-rights.test.ts`.
//
// THE SWITCHES DRAWN ARE THE SERVER'S ANSWER, NEVER THIS TABLE: Profil reads it only to keep the room of the
// switches still being read, and the mock layer to answer that read as the server does.
import type { Schemas } from "./contract-schemas";
import { rightsOf, type Right } from "./rights";

type NotificationType = Schemas["NotificationType"];

/**
 * The right each type asks, in the contract's order; `null` is a type every account receives
 * (`account.sign_in`: its own sessions, ruling Q4 A).
 */
export const NOTIFICATION_RIGHTS: Readonly<Record<NotificationType, Right | null>> = {
  "obligation.met": "trackers.view",
  "obligation.released": "trackers.view",
  "obligation.breached": "trackers.view",
  "tracker.ratio_low": "trackers.view",
  "tracker.disabled": "trackers.view",
  "crossseed.failed": "trackers.view",
  "acquisition.arrived": "acquisition.follow",
  "acquisition.to_handle": "acquisition.todo.view",
  "system.run_failed": "system.view",
  "system.disk_full": "system.view",
  "system.service_down": "system.view",
  "system.supervisor_down": "system.view",
  "account.sign_in": null,
};

/**
 * The types an account receives, in the contract's order.
 *
 * BY THE ROLE, NOT THE INSTANCE'S CEILING: the ceiling forbids this instance's writes, and receiving a type is not
 * one — the read-only instance still shows every choice the account holds, and its server refuses changing them.
 *
 * @param account The account as the server answers it.
 * @returns The types whose right it holds.
 */
export function typesReceivedBy(account: Schemas["Account"]): NotificationType[] {
  const rights = rightsOf({ ...account, forbiddenWrites: [] });
  return (Object.keys(NOTIFICATION_RIGHTS) as NotificationType[]).filter((one) => {
    const asked = NOTIFICATION_RIGHTS[one];
    return asked === null || rights.holds(asked);
  });
}
