import i18next from "i18next";

// Where a ladder stands — ONE derivation, read by the card that draws it and
// by the write that sets a card aside, so the two never name different rungs.

/**
 * The rung a card stands on: the one in motion, waiting or stopped; else the one
 * after the last passed — a rung the row never lived, before it, is not where it
 * stands — or the last when every one is passed.
 *
 * A ROW WHOSE SEARCH FOUND NOTHING stands on the search it passed: the next rung is not « to run », nothing
 * grabs until a search finds something, so it is neither named nor counted (row 585, I-01). A ladder with
 * no rung passed stands on the first it lived, never on one skipped (I-09).
 *
 * @param ladder The medium's rungs.
 * @param options `foundNothing`: the row's last search concluded no release is there yet.
 * @returns The current rung's index.
 */
export function currentRung(
  ladder: readonly { state: string }[], options: { foundNothing?: boolean } = {},
): number {
  // A rung never lived is not where it stands either, like one not reached.
  const active = ladder.findIndex(
    (rung) => rung.state !== "done" && rung.state !== "pending" && rung.state !== "skipped");
  if (active !== -1) return active;
  const done = ladder.map((rung) => rung.state).lastIndexOf("done");
  if (done === -1) return Math.max(ladder.findIndex((rung) => rung.state !== "skipped"), 0);
  if (options.foundNothing === true) return done;
  return Math.min(done + 1, ladder.length - 1);
}

/** The states of the copy to the triage area where nothing is being copied yet. */
const NOT_COPYING: ReadonlySet<string> = new Set(["pending", "waiting"]);

/**
 * The name a rung is spoken under on a card's chip and its panel's: in the present while the rung is not
 * done — to run, running, waiting, blocked or set aside (« identification », blocked) — in the past once it
 * is done (« identifié »). Operator, 2026-12-12, ruling A of row 415. The journey sheet names every rung in
 * the past, whatever its state, and reads `surfaces.ladder.rungs` itself.
 *
 * A SEARCH NOT STARTED IS WAITED FOR, never named as one under way: « recherche sur les trackers » stood over a film
 * just asked for, whose first search the next pass runs.
 *
 * NOR IS A COPY THAT WAITS ITS TURN: a finished download may stand a minute or two before it is taken up, and the card
 * said « copie dans la zone de tri » with nothing being copied.
 *
 * @param rung The rung's key.
 * @param state The rung's state.
 * @returns The rung's name.
 */
export function rungName(rung: string, state: string): string {
  if (rung === "searched" && state === "pending") return i18next.t("surfaces.ladder.searchAwaited");
  if (rung === "arrived" && NOT_COPYING.has(state)) return i18next.t("surfaces.ladder.copyAwaited");
  return i18next.t(`surfaces.ladder.${state === "done" ? "rungs" : "rungsInProgress"}.${rung}`);
}
