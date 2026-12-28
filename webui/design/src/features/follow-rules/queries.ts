// What the rules' screens ask the server for.
import { queryOptions } from "@tanstack/react-query";

import type { Schemas } from "../../lib/contract-schemas";
import { RULES_ADDRESS } from "../../lib/follow-rules";
import { read } from "../../lib/query-client";

/** One title a rule matched. */
export type RuleMatch = Schemas["RuleMatch"];
/** A rule and its titles. */
export type RuleMatches = Schemas["RuleMatches"];
/** What a rule matches on. */
export type Criterion = Schemas["FollowRule"]["criterion"];
/** Films, shows or both. */
export type Kinds = Schemas["FollowRule"]["kinds"];

/** What a preview is asked for. */
export type PreviewAsked = { criterion: Criterion; value: string; kinds: Kinds; sinceYear: number | null };

/**
 * One rule and its titles. READ AGAIN AT EVERY OPENING: what the library holds moves with no event of the rules'.
 *
 * @param ruleId The rule.
 * @returns The query.
 */
export const ruleMatchesQuery = (ruleId: number) => queryOptions({
  queryKey: [RULES_ADDRESS, ruleId, "matches"],
  queryFn: () => read<RuleMatches>(`${RULES_ADDRESS}/${ruleId}/matches`),
  refetchOnMount: "always",
});

/**
 * The studios, directors or collections a name names.
 *
 * @param criterion What is looked for.
 * @param name What was typed, asked once it was validated.
 * @returns The query.
 */
export const ruleSubjectsQuery = (criterion: Criterion, name: string) => queryOptions({
  queryKey: [`${RULES_ADDRESS}/subjects`, criterion, name],
  queryFn: () => read<Schemas["RuleSubject"][]>(`${RULES_ADDRESS}/subjects`, new URLSearchParams({ criterion, query: name })),
});

/** What every preview is kept under. */
export const PREVIEWS_KEY = `${RULES_ADDRESS}/preview`;

/**
 * What a rule would propose. READ AGAIN AT EVERY OPENING: whether the account already has the rule, and what it holds,
 * move with no word to the form; the server keeps the provider's answers.
 *
 * @param asked The rule stated.
 * @returns The query.
 */
export const rulePreviewQuery = ({ criterion, value, kinds, sinceYear }: PreviewAsked) => queryOptions({
  queryKey: [PREVIEWS_KEY, criterion, value, kinds, sinceYear],
  queryFn: () => read<Schemas["RulePreview"]>(PREVIEWS_KEY, new URLSearchParams({
    criterion, value, kinds, ...(sinceYear === null ? {} : { sinceYear: String(sinceYear) }),
  })),
  refetchOnMount: "always",
});
