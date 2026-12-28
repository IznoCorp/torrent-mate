// The account's follow rules, as every surface that names them reads them.
//
// HERE AND NOT IN A FEATURE: the rules' own screens read them, and so does the row of « Suivis » that leads to them;
// a feature never imports another (invariant 7).
import type { Schemas } from "./contract-schemas";
import { read } from "./query-client";

/** A follow rule, as the contract serves it. */
export type FollowRule = Schemas["FollowRule"];

/** The rules' address, and the prefix of every read that depends on them. */
export const RULES_ADDRESS = "/api/v1/acquisition/rules";

/** The account's rules, the newest first. */
export const followRulesQuery = {
  queryKey: [RULES_ADDRESS] as const,
  queryFn: () => read<FollowRule[]>(RULES_ADDRESS),
};
