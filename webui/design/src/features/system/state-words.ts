// A fact's state, said: ONE word and ONE tone per state code.
//
// The data carry a CODE; the word is the interface's (`states` in fr.json) and
// the tone is derived here, once, for the page and for the badge.
import type { Schemas } from "../../lib/contract-schemas";

type StateCode =
  | Schemas["ComponentState"]
  | Schemas["DiskFact"]["state"]
  | NonNullable<Schemas["IndexFact"]["state"]>
  | Schemas["SchedulerFact"]["state"];

/** The tone each state wears: what is fine is success, what needs doing warns, what is down alerts. */
const STATE_TONE: Record<StateCode, string> = {
  reachable: "success",
  on_time: "success",
  room: "success",
  succeeded: "success",
  none: "success",
  nearly_full: "warning",
  to_clean: "warning",
  offline: "alert",
  late: "alert",
  failed: "alert",
  frozen: "alert",
  // NOT KNOWN IS NEITHER FINE NOR A FAULT of its own: the engine down is the fault.
  unknown: "neutral",
};

/**
 * The tone a fact wears: its state's, or none for a quantity.
 *
 * @param fact The fact as the layer answers it.
 * @returns The operator's tone word, or none.
 */
export function factTone(fact: { state?: StateCode | null }): string | undefined {
  return fact.state ? STATE_TONE[fact.state] : undefined;
}
