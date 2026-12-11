// What a server event refreshes on the account: who is signed in, when an Admin
// moves what that account may do.
//
// The map is domain knowledge and lives with the domain (invariant 10,
// D-L10-1). `app/live-updates.ts` names this feature and nothing more.
import type { LiveRule } from "../../lib/live-rule";

/** Who is signed in, and what they may do. */
const ACCOUNT_KEY = ["/api/v1/auth/me"];

/** What a server event refreshes on the account. */
export const accountLiveRules: readonly LiveRule[] = [
  {
    types: ["AccountRightsChanged"],
    keys: [ACCOUNT_KEY],
    because:
      "the account's role or its rights moved (E8), and every surface that draws "
      + "by rights reads them off this answer. The server sends the event to the "
      + "accounts it concerns and to no other",
  },
];
