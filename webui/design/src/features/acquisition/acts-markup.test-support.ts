// What the panels of cards lead with, as the markup the tests read: one button an act, its words and its attributes.
//
// THE CARDS DRAW NONE OF THEM any more (`card-acts-in-panel.test.ts` holds that, and that their panel does): a test about
// which act a card asks, and what it carries, reads the one list both are made from.
import type { QueueCard } from "../../lib/engine-queue";
import type { Rights } from "../../lib/rights";
import { attributesMarkup } from "../../ui/tile";
import type { CardAct } from "./card-markup";

/** An account that may do everything. */
const EVERYTHING = { known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true } as unknown as Rights;

/**
 * Acts, as markup.
 *
 * @param acts The acts.
 * @returns One button each.
 */
export const actsMarkup = (acts: readonly CardAct[]): string =>
  acts.map((act) => `<button data-part="act"${attributesMarkup(act.attributes ?? {})}>${act.label}</button>`).join("");

/**
 * The acts cards of « À traiter » ask, as markup.
 *
 * @param stopped The cards stopped.
 * @param aside The cards set aside.
 * @param rights What the account may do.
 * @returns One button an act, in the cards' order.
 */
export async function todoActsMarkup(stopped: readonly unknown[], aside: readonly unknown[] = [], rights: Rights = EVERYTHING): Promise<string> {
  const { setAsideActs, todoActs } = await import("./todo-acts");
  return [...stopped.map((card) => todoActs(card as QueueCard, rights)), ...aside.map((card) => setAsideActs(card as QueueCard, rights))]
    .map(actsMarkup).join("");
}
