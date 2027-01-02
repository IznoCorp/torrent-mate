// What a panel needs, asked for by whoever opens it: a tap, an address, a notification, a desktop's row.
import type { QueryClient } from "@tanstack/react-query";

import { accountQuery, heldRights } from "../lib/account";
import { mayRead } from "../lib/rights";
import type { PanelNeed } from "../ui/panel/contract";

/**
 * Reads a panel's needs, those the account may not read left out.
 *
 * WHO IS ASKING IS READ FIRST where a need is under a right: at the start of the application the account has not landed,
 * nothing says it may, and the read was then left out for as long as the panel stayed.
 *
 * @param client The query cache.
 * @param needs The needs.
 * @returns Once each has answered or failed.
 */
export async function askNeeds(client: QueryClient, needs: readonly PanelNeed[]): Promise<void> {
  const ask = (need: PanelNeed) => client.prefetchQuery(need);
  const landed = heldRights().known ? Promise.resolve() : client.ensureQueryData(accountQuery).then(() => undefined, () => undefined);
  await Promise.all(needs.map((need) => (need.right === undefined || heldRights().known
    ? mayRead(need, heldRights) ? ask(need) : undefined
    : landed.then(() => (mayRead(need, heldRights) ? ask(need) : undefined)))));
}
