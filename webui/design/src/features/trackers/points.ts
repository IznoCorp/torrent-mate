// An account's seeding points in words: the tracker's own name for them, the balance, and what they earn.
//
// ONE TRACKER, ONE UNIT: C411 counts in Zen, v3x in tokens, and nothing here adds or compares the two.
// SHOWN, NEVER SPENT: no gesture leads from these lines to a shop.
import i18next from "i18next";
import type { Schemas } from "../../lib/contract-schemas";
import type { FactLine } from "../../ui/panel/contract";
import { written } from "../../lib/byte-size";
import { dayOf } from "./format";

type Points = Schemas["TrackerPoints"];

// The most decimals a figure of points is written with; a whole one carries none.
const DECIMALS = 2;

/**
 * A sentence of the points, in the interface's language.
 *
 * @param key The sentence's key under the points' words.
 * @param values What it names.
 * @returns The sentence.
 */
function say(key: string, values: Record<string, string> = {}): string {
  return i18next.t(`screens.trackers.points.${key}`, values);
}

/**
 * An amount of points, as it is written.
 *
 * @param amount The amount, or null when the tracker did not give it.
 * @returns The figure, or that it was not given: never a zero for an unknown.
 */
function amountOf(amount: number | null): string {
  return amount === null ? say("notGiven") : written(amount, Number.isInteger(amount) ? 0 : DECIMALS);
}

/**
 * The balance on one line, for a tracker's row.
 *
 * @param points The account's points.
 * @returns The line.
 */
export function pointsLine(points: Points): string {
  return say("balance", { name: say(`names.${points.unit}`), amount: amountOf(points.balance) });
}

/**
 * The points as facts of the tracker's panel: the balance, then the gain the tracker lets one measure.
 *
 * @param points The account's points.
 * @returns The lines.
 */
export function pointsFacts(points: Points): FactLine[] {
  const name = say(`names.${points.unit}`);
  return [
    { c: name, v: amountOf(points.balance) },
    ...(points.perHour === null ? [] : [{ c: say("perHour", { name }), v: amountOf(points.perHour) }]),
    ...(points.earned === null ? [] : [{
      c: say("earned", { name, date: dayOf(points.earned.since) }), v: amountOf(points.earned.amount),
    }]),
  ];
}

/**
 * When the account's figures were read, as the panel names it.
 *
 * @returns The fact's name.
 */
export function readAtLabel(): string {
  return say("readAt");
}
