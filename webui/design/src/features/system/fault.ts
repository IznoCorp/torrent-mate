// The simulated fault, on both lists it alters.
//
// Everything on this machine is green, and a screen that can only be green
// cannot be judged: the operator has no way of knowing what they would see the
// day something stops. So the store's `fault` replays one — declared, never
// passed off as read from the system.
//
// A stopped SERVICE and an overdue SCHEDULER are two different sentences. A
// service is late by nothing: it is up or it is not. A scheduler is late by a
// DURATION, and the duration is the whole of what one needs — « il y a trois
// jours » on an hourly job says more than any word could.
//
// ONLY THE FACTS ARE ALTERED — a state, an instant — and the rows compose their
// words from them as they do for any answer (`./compose`).
//
// ONE ROW, CHOSEN BY ITS IDENTITY, NEVER BY ITS POSITION, and that is the
// whole correctness of it: a reordering of the list the layer answers would
// move a positional fault onto another job. AND WHEN NO ROW MATCHES, NOTHING IS
// SUBSTITUTED — the holds that read this state require exactly one alerting row,
// so an id renamed on one side only falls loudly.
import type { Schemas } from "../../lib/contract-schemas";

/** The service drawn stopped, and the job drawn late. */
export const FAULTY_SERVICE: Schemas["ServiceFact"]["id"] = "supervisor";
export const LATE_JOB: Schemas["SchedulerFact"]["id"] = "health-check";

// How late the late job is: three days, and a minute so the age reads « 3 ».
const LATE_BY_SECONDS = 3 * 86400 + 60;

/**
 * Replays a list of services or schedulers with the named row altered.
 *
 * @param rows The healthy list, as the layer answers it, in any order.
 * @param id The row to alter.
 * @param down What it holds while down.
 * @returns The same list, in the same order; no row matching means no row altered.
 */
export function withOneRowDown<Row extends { id: string }>(
  rows: Row[],
  id: string,
  down: (row: Row) => Partial<Row>,
): Row[] {
  return rows.map((row) => (row.id === id ? { ...row, ...down(row) } : row));
}

/**
 * The services with the engine stopped since it was last looked at.
 *
 * Shared by the page's replay and by Système's badge, so what the page draws
 * stopped is what the badge counts — one derivation.
 *
 * @param services The healthy list.
 * @returns The list with the engine drawn stopped.
 */
export function servicesDown(services: Schemas["ServiceFact"][]): Schemas["ServiceFact"][] {
  return withOneRowDown(services, FAULTY_SERVICE, (row) => ({ state: "offline", since: row.checkedAt }));
}

/**
 * The schedulers with the hourly check three days late.
 *
 * @param schedulers The healthy list.
 * @param now The moment it is read at, in milliseconds.
 * @returns The list with that job drawn late.
 */
export function schedulersDown(
  schedulers: Schemas["SchedulerFact"][],
  now: number = Date.now(),
): Schemas["SchedulerFact"][] {
  return withOneRowDown(schedulers, LATE_JOB, () => ({ state: "late", lastAt: now / 1000 - LATE_BY_SECONDS }));
}
