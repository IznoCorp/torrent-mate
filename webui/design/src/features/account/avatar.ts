// The signed-in picture, placed in the top bar once the account is known.
//
// The server serves the account's picture with the rest of the account
// (`/api/v1/auth/me`), so the bar shows what that read answered — the same answer
// the account page and its menu read, through the same query definition. The
// bar is the frame's; the feature hands the picture to its door
// (`lib/topbar-avatar.ts`).
import type { QueryClient } from "@tanstack/react-query";
import { showAvatar } from "../../lib/topbar-avatar";
import { accountQuery, type Account } from "./queries";

/**
 * Asks for the account and shows it in the top bar — and again whenever the
 * signed-in account's answer moves (a sign-in, a named state's identity).
 *
 * A read that fails leaves the bar's avatar as the markup drew it: the bar has
 * nothing else to say about an account it could not read, and the account page
 * says the failure where it is asked for.
 *
 * @param queryClient The shared cache the boot created.
 */
export function installSignedInAvatar(queryClient: QueryClient): void {
  const show = (account: Account | undefined) => {
    if (account) showAvatar(account.avatar ?? "", account.name);
  };
  // THE CACHE IS WATCHED, not one observer: the cache is emptied and refilled
  // by a reset, and an observer would keep reading the entry it was given.
  queryClient.getQueryCache().subscribe((event) => {
    if (event.type !== "updated" || event.query.queryKey[0] !== accountQuery.queryKey[0]) return;
    // THE ACCOUNT'S OWN ENTRY, not whatever the moving one holds: another
    // answer filed under the same address is not an account.
    show(queryClient.getQueryData<Account>(accountQuery.queryKey));
  });
  void queryClient.fetchQuery(accountQuery).then(show, () => undefined);
}
