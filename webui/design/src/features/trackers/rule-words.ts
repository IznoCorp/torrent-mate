// A seeding rule in words — THE ONE WAY a rule is written (row 960).
//
// An obligation is judged under the stricter of the rule written on it when it was added and its
// tracker's rule today; the panel says which. Every rule it names — the binding one, the written one,
// today's — is written here, with the setting formatter the tracker's own panel and Réglages write the
// same floors with (`settingInWords`): a ratio to one decimal, a seed time in its largest whole unit.
// Never two ways to write one rule.
import i18next from "i18next";
import type { Schemas } from "../../lib/contract-schemas";
import { settingInWords } from "../../lib/setting-words";

/** One rule, as the contract serves it: what meets it and its floors. */
export type RuleTerms = Pick<Schemas["ObligationRule"], "seedRule" | "minimumRatio" | "minimumSeedTimeSeconds">;

// The decimals a ratio floor is written with at least: the tracker's settings write `min_ratio` so.
const RATIO_PRECISION = 1;

/**
 * A rule in the interface's words: « ratio 1,0 ou 3 jours », « 2 jours, sans ratio », « règles non renseignées ».
 *
 * @param rule The rule.
 * @returns The rule in words.
 */
export function ruleInWords(rule: RuleTerms): string {
  return i18next.t(`screens.torrents.panel.rule.${rule.seedRule}`, {
    ratio: settingInWords("float", rule.minimumRatio, RATIO_PRECISION),
    time: settingInWords("duration", rule.minimumSeedTimeSeconds),
  });
}

/** What the « Règle appliquée » line needs of an obligation. */
type Judged = RuleTerms & Pick<Schemas["Obligation"], "ruleShown" | "writtenRule" | "todayRule">;

/**
 * Which rule an obligation's floors are, in words; null when the written rule and today's judge alike.
 *
 * @param obligation The obligation, its binding rule and the two it was taken from.
 * @returns The « Règle appliquée » line's value, or null when there is nothing to say.
 */
export function ruleShownInWords(obligation: Judged): string | null {
  const today = obligation.todayRule;
  if (obligation.ruleShown === "same" || today === null) return null;
  const said = {
    rule: ruleInWords(obligation),
    written: ruleInWords(obligation.writtenRule),
    today: ruleInWords(today),
  };
  const key = { today: "ruleShownToday", written: "ruleShownWritten", mixed: "ruleShownMixed" }[obligation.ruleShown];
  return i18next.t(`screens.torrents.panel.${key}`, said);
}
