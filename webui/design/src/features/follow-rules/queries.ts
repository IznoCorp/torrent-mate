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

/**
 * What a rule would propose.
 *
 * @param asked The rule stated.
 * @returns The query.
 */
export const rulePreviewQuery = ({ criterion, value, kinds, sinceYear }: PreviewAsked) => queryOptions({
  queryKey: [`${RULES_ADDRESS}/preview`, criterion, value, kinds, sinceYear],
  queryFn: () => read<Schemas["RulePreview"]>(`${RULES_ADDRESS}/preview`, new URLSearchParams({
    criterion, value, kinds, ...(sinceYear === null ? {} : { sinceYear: String(sinceYear) }),
  })),
});
