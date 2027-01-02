// THE ACCOUNT'S ENTRY PAGE, kept where the address model reads it (round 10 Q7).
//
// The first page of the role's bar, in bar order — or its only page, or the
// first menu page it opens, or the page that says it opens none. The frame
// derives it from the rights the moment they are read, and whenever they move;
// Back, the exit guard and the bare root read it through `addressSeam`.
//
// AND THE MENU GOES WITH THE PAGES: a role that opens no page has no menu
// button to raise one (ruling 22, precision) — only the way out.
import { useRemoteEverReady } from "../lib/remote-offered";
import { useLayoutEffect } from "react";

import { entryPageFor, opensFor, rowFor } from "./navigation";
import { useRights } from "../lib/account";
import { HOME_PAGE, PAGE_PATHS, setEntryPage } from "../lib/addresses";
import type { Rights } from "../lib/rights";
import { useUiState } from "../lib/store-access";
import { landSignedIn } from "./frame-verbs";
import { entryUnwinding } from "./layers";
import { replacePath, walk } from "./page-switch";
import { standingIndex } from "./trail";
import { useWithdrawal } from "./withdrawal";

// The button that raises the menu, in the header's static markup.
const MENU_BUTTON = '[data-part="shell/header"] [data-drawer]';
// The page a role that opens nothing lands on.
const NO_ACCESS = "no-access";

/**
 * The page an account is moved to from the home page it does not open, or from « opens no page » when it opens one.
 *
 * THE BARE ROOT, a sign-in and Retour's floor all stand on `HOME_PAGE` before the account is read: a role without
 * Acquisition signed in and read « this address leads nowhere » (dev, 2026-12-26, twice).
 *
 * « OPENS NO PAGE » IS THE ACCOUNT'S STATE, not an address: typed, or kept open while its role was given rights, it
 * said so to an account that opens some.
 *
 * @param rights What the account may do.
 * @param page The page drawn.
 * @param pathname The address in the bar: a screen over that page keeps its own.
 * @returns The account's entry page, or undefined when it is not moved.
 */
export function movedFromHome(rights: Rights & { known: boolean }, page: string, pathname: string): string | undefined {
  if (!rights.known) return undefined;
  if (page === NO_ACCESS && pathname === PAGE_PATHS[NO_ACCESS]) {
    const entry = entryPageFor(rights);
    return entry === NO_ACCESS ? undefined : entry;
  }
  const home = rowFor(HOME_PAGE);
  if (page !== HOME_PAGE || pathname !== PAGE_PATHS[HOME_PAGE]) return undefined;
  return home === undefined || opensFor(home, rights) ? undefined : entryPageFor(rights);
}

/** Keeps the entry page and the menu button in step with the account's rights. */
export function EntryPage(): null {
  const rights = useRights();
  // A page may open on what the server holds: drawn again when that is known.
  useRemoteEverReady();
  const entry = rights.known ? entryPageFor(rights) : undefined;
  const page = String(useUiState().page ?? "");
  useLayoutEffect(() => {
    if (entry === undefined) return;
    setEntryPage(entry);
    // SAID ON THE DOCUMENT, so a reader can tell where this account enters
    // without composing it again.
    document.documentElement.dataset.entryPage = entry;
    const button = document.querySelector<HTMLElement>(MENU_BUTTON);
    if (button) button.hidden = entry === NO_ACCESS;
  }, [entry]);
  const row = rowFor(page);
  useWithdrawal((held) => row === undefined || opensFor(row, held));
  const moved = movedFromHome(rights, page, typeof location === "undefined" ? "" : location.pathname);
  useLayoutEffect(() => {
    if (moved === undefined) return;
    const land = (): boolean => {
      // THROUGH THE GATE'S OWN LANDING: only `frame-verbs.ts` switches a page.
      landSignedIn(moved);
      // THE ENTRY STOOD ON BECOMES THE ENTRY PAGE'S, and it is the floor: Retour from it arms the exit, as on any other.
      if (replacePath([{ page: moved, at: standingIndex() }])) walk.homeFloorExists = true;
      return true;
    };
    // A PANEL'S OWN ENTRY IS STILL BEING TAKEN BACK (`useWithdrawal`): the page's is written once it has landed.
    if (entryUnwinding()) walk.afterUnwind = land;
    else land();
  }, [moved]);
  return null;
}
