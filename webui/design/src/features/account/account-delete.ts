// The deletion of an account, from its panel in « Comptes » (§ 17).
//
// WHAT IT ASKED FOR STAYS: its follows and its requests go on, said to be a removed account's, and « Réaffecter »
// gives them to another. The confirmation says so, and says that a person of the Plex server who signs in again is
// given a new account — keeping them out is the access switch's.
//
// OFFERED ONLY WHERE THE SERVER WOULD TAKE IT: to an Admin, on an account that is neither the Plex server's owner
// nor the Admin's own. The last Admin is then never offered: the one who looks is another.
import i18next from "i18next";
import type { QueryClient } from "@tanstack/react-query";
import { IN_FLIGHT, flightOf, fly } from "../../lib/acts-in-flight";
import { accountsQuery } from "../../lib/account";
import type { Schemas } from "../../lib/contract-schemas";
import { bypassesRights } from "../../lib/rights";
import { HELD, send } from "../../lib/query-client";
import { closePanelOf, currentPanel } from "../../lib/panel-opening";
import { dialog, panel, toast } from "../../lib/shell-doors";
import { neverHeldWords } from "../../lib/unsent-words";
import { registerVerb } from "../../lib/verbs";
import type { PanelBlock } from "../../ui/panel/contract";
import { ROSTER_CHANGE } from "./roster-change";

/**
 * Whether an account's deletion is offered to who looks at it.
 *
 * @param account The account looked at.
 * @param manager The signed-in account.
 * @returns True for an Admin, on any account but the Plex server's owner and its own.
 */
export function deletionOffered(account: Schemas["AccountSummary"], manager: Schemas["Account"] | undefined): boolean {
  return manager !== undefined && bypassesRights(manager.role)
    && account.signInKind !== "owner" && account.id !== manager.id;
}

/**
 * The deletion's block on an account's panel.
 *
 * @param account The account.
 * @param manager The signed-in account.
 * @param flight The roster change that is out, if any.
 * @returns The block, or null where the deletion is not offered.
 */
export function accountDeletion(
  account: Schemas["AccountSummary"], manager: Schemas["Account"] | undefined, flight: string | undefined,
): PanelBlock | null {
  if (!deletionOffered(account, manager)) return null;
  return {
    type: "actions",
    actions: [{
      text: i18next.t(flight === `account-delete:${account.id}`
        ? "screens.accounts.accountDelete.deleting" : "screens.accounts.accountDelete.act"),
      ton: "danger",
      desactive: flight !== undefined,
      target: { "account-delete": account.id },
    }],
  };
}

/**
 * Asks before an account is deleted, naming it and saying what stays (NE-DOIT-PAS-6).
 *
 * @param client The cache the roster is read from.
 * @param account The account.
 */
function askToDelete(client: QueryClient, account: Schemas["AccountSummary"]): void {
  const say = (key: string) => i18next.t(`screens.accounts.accountDelete.${key}`, { name: account.name });
  const lines = ["body", "kept", ...(account.signInKind === "plex" ? ["plex"] : [])];
  dialog?.open({
    heading: say("heading"),
    body: lines.map((key) => ({ type: "paragraph" as const, runs: [{ text: say(key) }] })),
    actions: [
      { text: say("confirm"), tone: "danger", run: () => void deleteAccount(client, account) },
      { text: say("cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

/**
 * Deletes one account, then reads the roster again; a refusal is said in its code's words.
 *
 * @param client The cache.
 * @param account The account.
 */
async function deleteAccount(client: QueryClient, account: Schemas["AccountSummary"]): Promise<void> {
  const tappedIn = currentPanel();
  const flown = fly(ROSTER_CHANGE, `account-delete:${account.id}`, () => deleted(client, account, tappedIn));
  // « Suppression… » ON THE PANEL STILL OPEN, from the confirmation to the answer; a refusal gives the button back.
  panel?.redraw();
  if ((await flown) !== IN_FLIGHT) panel?.redraw();
}

/**
 * The deletion itself: the ask, then every list that names a requester read again, or the refusal said.
 *
 * @param client The cache.
 * @param account The account.
 * @param tappedIn The panel the deletion was asked from.
 */
async function deleted(client: QueryClient, account: Schemas["AccountSummary"], tappedIn: number | null): Promise<void> {
  try {
    const answer = await send("DELETE", `/api/v1/accounts/${encodeURIComponent(account.id)}`);
    closePanelOf(tappedIn);
    if (answer === HELD) return;
    await client.refetchQueries({ queryKey: accountsQuery.queryKey });
    // THE CARDS THAT NAME IT say it is removed at their next draw.
    void client.invalidateQueries({ predicate: ({ queryKey }) => /acquisition|staging/.test(String(queryKey[0])) });
    toast?.show({ message: i18next.t("screens.accounts.accountDelete.done", { name: account.name }) });
  } catch (failure) {
    // NEVER HELD, AND POSSIBLY DELIVERED: the roster is marked stale, so the next answer shows the truth.
    await client.invalidateQueries({ queryKey: accountsQuery.queryKey, refetchType: "none" });
    toast?.show({ message: neverHeldWords(failure, "screens.accounts.accountDelete.refused") });
  }
}

/**
 * Declares the deletion to the tap registry.
 *
 * @param client The cache the roster is read from.
 */
export function installAccountDeletion(client: QueryClient): void {
  registerVerb("account-delete", (id) => {
    if (flightOf(ROSTER_CHANGE) !== undefined) return;
    const account = client.getQueryData<Schemas["Roster"]>(accountsQuery.queryKey)?.accounts.find((one) => one.id === id);
    if (account !== undefined) askToDelete(client, account);
  });
}
