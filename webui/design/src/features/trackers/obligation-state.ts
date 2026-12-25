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

/** Where an obligation stands: still owed, met, broken in the torrent's presence, or released. */
export type ObligationState = "running" | "met" | "broken" | "released";

/**
 * Where an obligation stands, as the server serves it.
 *
 * @param obligation The obligation an entry owes.
 * @returns `released` once it ended early; `met` when a dated meeting stands at or before a breach stamp;
 *   `broken` once a breach is stamped with no such meeting; `running` while it is owed (also when an older
 *   stamp met it under a looser rule); `met` once the binding rule holds it met, dated (`satisfiedAt`) or
 *   not (`satisfiedBy` alone).
 */
export function stateOf(obligation: Obligation): ObligationState {
  if (obligation.releasedAt !== null) return "released";
  if (obligation.breachedAt !== null) {
    const metBefore =
      obligation.satisfiedAt !== null &&
      obligation.satisfiedAt <= obligation.breachedAt;
    return metBefore ? "met" : "broken";
  }
  if (obligation.metEarlierAt !== null) return "running";
  return obligation.satisfiedAt !== null || obligation.satisfiedBy !== null
    ? "met"
    : "running";
}
