// What follows a creation of « Comptes » that succeeded: the list read again, the page left, and the creation SAID.
//
// The page closed on the list without a word (played on dev, 2026-12-26): among other rows, nothing told the
// manager that the account had been created, nor which one.
import type { QueryClient } from "@tanstack/react-query";

import { accountsQuery } from "../../lib/account";
import { forgetDraft } from "../../lib/screen-draft";
import { bridge, toast } from "../../lib/shell-doors";

/**
 * Leaves a creation page whose form is done with: its draft goes first, or the way back would ask what becomes of it.
 *
 * ONLY WHILE IT IS THE PAGE DRAWN: a reader who left while the creation was under way is not sent back from elsewhere.
 *
 * @param address The page's address.
 */
export function leaveForm(address: string): void {
  forgetDraft(address);
  if (decodeURIComponent(location.pathname) === address) bridge.back();
}

/**
 * Leaves a creation page for the list that now holds what was created.
 *
 * @param client The query cache.
 * @param address The page's address.
 * @param words What was created, by its name.
 */
export async function leaveCreated(client: QueryClient, address: string, words: string): Promise<void> {
  await client.refetchQueries({ queryKey: accountsQuery.queryKey });
  leaveForm(address);
  toast?.show({ message: words });
}
