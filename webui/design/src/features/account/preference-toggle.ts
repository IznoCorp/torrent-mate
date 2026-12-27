// One notification type's switch: the choice shown at the tap, its write, and what a refusal undoes.
//
// OUT OF THE SECTION so the act is one function a test runs as the switch runs it. The switch moves at the tap
// (the choice is the acknowledgement), and its write is IN FLIGHT until the server answers: the section draws
// the switch off meanwhile, because two writes of one type can land in either order and leave the switch
// showing the opposite of what the server kept.
import type { QueryClient } from "@tanstack/react-query";
import { fly } from "../../lib/acts-in-flight";
import { HELD, send } from "../../lib/query-client";
import { sayWriteHeld } from "../../lib/say-write-failure";
import { toast } from "../../lib/shell-doors";
import type { components } from "../../contract/types";

export type Preferences = components["schemas"]["NotificationPreferences"];
export type NotificationType = components["schemas"]["NotificationType"];

/** The key the account's switches are held under. */
export const PREFERENCES_KEY = ["/api/v1/notifications/preferences"];

/**
 * The name one type's write flies under.
 *
 * @param type The notification type.
 * @returns The act's name.
 */
export function preferenceAct(type: NotificationType): string {
  return `notification-preference:${type}`;
}

/**
 * Switches one type on or off: shown at once, written, and on a refusal said refused and read again.
 *
 * @param client The cache the section reads.
 * @param type The notification type.
 * @param enabled Whether it is wanted from now on.
 * THE REFUSAL OF THE TRY BEFORE LEAVES AT THE TAP, and the success is said: « « Ratio bas » n'a pas été changé »
 * stood over a switch that had just changed (rehearsal, 2026-12-27).
 *
 * @param said The sentences each ending says, in the reader's language.
 */
export async function togglePreference(
  client: QueryClient, type: NotificationType, enabled: boolean, said: { refused: string; changed: string },
): Promise<void> {
  await fly(preferenceAct(type), String(enabled), async () => {
    const up = toast?.read?.();
    if (up?.shown === true && up.message?.message === said.refused) toast?.hide();
    // OPTIMISTIC, and on a refusal SAID refused, then rolled back by a fresh read.
    client.setQueryData<Preferences>(PREFERENCES_KEY, (held) =>
      held && { preferences: held.preferences.map((one) => (one.type === type ? { ...one, enabled } : one)) });
    try {
      const answer = await send("PUT", `/api/v1/notifications/preferences/${encodeURIComponent(type)}`, { enabled });
      // KEPT BY THE OUTBOX ([850]): the switch shows the choice, and the words say it has not left yet.
      if (answer === HELD) sayWriteHeld();
      else toast?.show({ message: said.changed });
    } catch {
      toast?.show({ message: said.refused });
      await client.invalidateQueries({ queryKey: PREFERENCES_KEY });
    }
  });
}
