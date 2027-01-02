// A card's acts, at the head of its panel.
//
// NO ACT STANDS ON A CARD of « Suivis », « En cours » nor « À traiter » (the operator, 2027-01-01: « les boutons d'action,
// ils sont dans le panneau bas qui s'ouvre. Ils sont pas sur la carte »): a tap on the card opens its panel, and what the
// card asks is the first thing it offers. The list of them stays one derivation — `follow-acts.ts`, `now-acts.ts`,
// `todo-acts.ts` — read here, and by the count of « À traiter » (`todo-list.ts`).
import { icons } from "../../lib/shell-doors";
import type { Action } from "../../ui/panel/contract";
import type { CardAct } from "./card-markup";

/** The mark of an act that takes something away. */
const DANGER = "danger";

/** The acts that take something away, by their verb. */
const TAKES_AWAY: ReadonlySet<string> = new Set([
  "journey-abandon", "lost-abandon", "plex-abandon", "staging-delete", "request-drop", "episode-set-aside",
]);

/** The verbs whose card says more than their panel's own words: what is answered behind them. */
const CARD_WORDS: ReadonlySet<string> = new Set(["journey", "profile"]);

/** The verb a target names: its first key. */
const verbOf = (target: Action["target"]): string => Object.keys(target ?? {})[0] ?? "";

/**
 * What tells one act from another: its verb, and for a follow the medium, since a panel may offer to follow two.
 *
 * @param act The act.
 * @returns Its key.
 */
function keyOf(act: Action): string {
  const verb = verbOf(act.target);
  if (verb !== "follow") return verb;
  const ids = JSON.parse(String(act.target?.["follow-ids"] ?? "{}")) as Record<string, unknown>;
  return [verb, ...Object.keys(ids).sort().map((provider) => `${provider}:${String(ids[provider])}`)].join("|");
}

/**
 * A card's act, as a panel draws one.
 *
 * @param act The act.
 * @returns The panel's act, in its card's words.
 */
export function asPanelAct(act: CardAct): Action {
  const target = Object.fromEntries(Object.entries(act.attributes ?? {})
    .filter(([name]) => name.startsWith("data-")).map(([name, value]) => [name.slice("data-".length), value]));
  const takes = TAKES_AWAY.has(verbOf(target));
  return { text: act.label, icone: takes ? icons.trash : icons.right, target, ...(takes ? { ton: DANGER } : {}) };
}

/**
 * Puts a card's acts at the head of its panel's.
 *
 * EACH ONCE: one the panel already offers is moved, in the panel's own words; one it does not is added, so none is lost.
 * WHAT TAKES AWAY COMES AFTER WHAT SETTLES: a panel never leads with « Abandonner » where something else is offered.
 *
 * @param asked The card's acts, in their order.
 * @param led What the panel leads with by itself.
 * @param others Everything else it offers.
 * @returns The panel's first acts, and the others, those moved taken out of them.
 */
export function cardActsFirst(asked: readonly CardAct[], led: readonly Action[], others: readonly Action[]):
  { first: Action[]; others: Action[] } {
  if (asked.length === 0) return { first: [...led], others: [...others] };
  const held = new Map([...others, ...led].map((act) => [keyOf(act), act]));
  const moved = new Map(asked.map(asPanelAct).map((act) => {
    const own = held.get(keyOf(act));
    return [keyOf(act), own === undefined ? act : CARD_WORDS.has(verbOf(act.target)) ? { ...own, text: act.text } : own];
  }));
  // THE SAME SEARCH UNDER ANOTHER VERB: a removed download's card and its follow both offer it, and it is drawn once.
  const search = moved.get("search-again")?.text;
  const left = (acts: readonly Action[]) => acts.filter((act) =>
    !moved.has(keyOf(act)) && !(verbOf(act.target) === "sheetprim" && act.text === search));
  const all = [...moved.values()];
  const settling = [...all.filter((act) => act.ton !== DANGER), ...left(led)];
  const first = [...settling, ...all.filter((act) => act.ton === DANGER)];
  return {
    first: first.map((act, index) => ({ ...act, ton: act.ton === DANGER ? DANGER : index === 0 ? "primary" : undefined })),
    others: left(others),
  };
}
