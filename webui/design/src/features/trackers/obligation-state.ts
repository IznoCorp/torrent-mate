// Where an obligation stands — ONE derivation, read by the torrent's card, its panel, the removal
// confirmations and the alert, so that none of them judges the obligation again on its own.
//
// THE SERVER JUDGES; THE SCREEN READS. An obligation is served with its judgement — which rule binds it,
// whether the binding rule holds it met (`satisfiedBy`), whether an older stamp was lost to a stricter
// rule (`metEarlierAt`) — and with the dates of what happened to it (`releasedAt`, `breachedAt`,
// `satisfiedAt`). A row met since a stricter rule bound it is served met with NO `satisfiedAt` (the old
// stamp dates a looser rule, row 960): a reader that tested `satisfiedAt` alone said « en cours » beside a
// panel saying « terminée » (row 1005).
//
// THE ORDER: a release is the last news; then a breach — unless a dated meeting stands at or before it: the
// server stamps a breach on EVERY unreleased row under a replaced path, a met one included (a show folder
// holding a met season and an owed one stamps both), and a row met before its folder was replaced is met,
// never « rompue »; then a meeting lost to a stricter rule (owed again); then a meeting.
import type { Obligation } from "./queries";

/**
 * Where an obligation stands: still owed, owed under no rule that is written (`unknown`), met, broken in the
 * torrent's presence, released, or `nothingOwed`, a cross-seed's.
 */
export type ObligationState = "running" | "unknown" | "met" | "broken" | "released" | "nothingOwed";

/**
 * Where an obligation stands, as the server serves it.
 *
 * @param obligation The obligation an entry owes.
 * @returns `nothingOwed` for a cross-seed's, whatever was stamped on it; `released` once it ended early; `met` when a dated meeting stands at or before a breach stamp;
 *   `broken` once a breach is stamped with no such meeting; `running` while it is owed (also when an older
 *   stamp met it under a looser rule); `unknown` where it would be `running` but its tracker's rules are not
 *   written (`seedRule` unknown): no duration is owed and nothing progresses, so no printer says one; `met`
 *   once the binding rule holds it met, dated (`satisfiedAt`) or not (`satisfiedBy` alone).
 */
export function stateOf(obligation: Obligation): ObligationState {
  // A CROSS-SEED OWES NOTHING (ruling 2027-01-01): it downloaded nothing.
  if (obligation.crossSeedOf != null) return "nothingOwed";
  if (obligation.releasedAt !== null) return "released";
  if (obligation.breachedAt !== null) {
    const metBefore =
      obligation.satisfiedAt !== null &&
      obligation.satisfiedAt <= obligation.breachedAt;
    return metBefore ? "met" : "broken";
  }
  const met = obligation.satisfiedAt !== null || obligation.satisfiedBy !== null;
  if (met && obligation.metEarlierAt === null) return "met";
  // UNKNOWN IS NEVER FREE, NOR A DURATION (row 1019): a row whose rules are not written is served floors of 0
  // that mean nothing — « 0 h » and « en cours » would say a duration and a progress that do not exist.
  return obligation.seedRule === "unknown" ? "unknown" : "running";
}

/**
 * Whether an obligation still stands: nothing has closed it, whether or not its rules are written.
 *
 * @param obligation The obligation an entry owes.
 * @returns True while it is `running` or `unknown` — what a removal or a cross-seed cut would close.
 */
export function standsOpen(obligation: Obligation): boolean {
  const state = stateOf(obligation);
  return state === "running" || state === "unknown";
}
