// What follows a creation of « Comptes » that succeeded: the list read again, the page left, and the creation SAID.
//
// The page closed on the list without a word (played on dev, 2026-12-26): among other rows, nothing told the
// manager that the account had been created, nor which one.
import type { QueryClient } from "@tanstack/react-query";

import { accountsQuery } from "../../lib/account";
import { bridge, toast } from "../../lib/shell-doors";

/**
 * Leaves a creation page for the list that now holds what was created.
 *
 * @param client The query cache.
 * @param words What was created, by its name.
 */
export async function leaveCreated(client: QueryClient, words: string): Promise<void> {
  await client.refetchQueries({ queryKey: accountsQuery.queryKey });
  bridge.back();
  toast?.show({ message: words });
}
