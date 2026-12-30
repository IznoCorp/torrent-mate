// What a server event refreshes on the account: who is signed in, when an Admin
// moves what that account may do.
//
// The map is domain knowledge and lives with the domain (invariant 10,
// D-L10-1). `app/live-updates.ts` names this feature and nothing more.
import type { LiveRule } from "../../lib/live-rule";

/** Who is signed in, and what they may do. */
const ACCOUNT_KEY = ["/api/v1/auth/me"];

/** Which notifications the account takes. */
const PREFERENCES_KEY = ["/api/v1/notifications/preferences"];

/** The accounts and their roles, « Comptes » and its panels. */
const ROSTER_KEY = ["/api/v1/accounts"];

/** Where the account is signed in, « Appareils connectés ». */
const SESSIONS_KEY = ["/api/v1/auth/sessions"];

/** What the account was told, « Avis ». */
const NOTICES_KEY = ["/api/v1/notices"];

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
  {
    types: ["OwnAccountMoved"],
    keys: [ACCOUNT_KEY, PREFERENCES_KEY, SESSIONS_KEY, NOTICES_KEY],
    because:
      "a device signed in or was signed out, something was told, or the account chose its language or what it is "
      + "notified of on another device: an open Profil said neither, a sign-in the person "
      + "does not recognise first of all. The server sends the event to that account alone",
  },
  {
    types: ["RosterChanged"],
    keys: [ROSTER_KEY],
    because:
      "an account or a role was written, in this tab, in another one or by another manager: a panel left open kept "
      + "saying the role before until the page was reloaded",
  },
];
