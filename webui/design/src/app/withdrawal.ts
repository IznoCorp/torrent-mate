// What is said when a right withdrawn takes away the page or the screen being read.
import { useLayoutEffect, useRef } from "react";
import i18next from "i18next";
import { useRights } from "../lib/account";
import type { Rights } from "../lib/rights";
import { panel, toast } from "../lib/shell-doors";

/**
 * Says that a page or a screen left with a right, and closes the panel open over it.
 *
 * A ROLE TAKEN AWAY TURNED THE PAGE INTO ANOTHER WITHOUT A WORD, a follow's panel still open over it on a phone.
 *
 * @param opens Whether rights open what is drawn.
 * @param saidInPlace Whether the screen says it itself, where it stood: a message over it would say it twice.
 */
export function useWithdrawal(opens: (rights: Rights) => boolean, saidInPlace = false): void {
  const rights = useRights();
  const before = useRef<Rights | null>(null);
  useLayoutEffect(() => {
    const left = withdrawnWith(before.current, rights, opens);
    before.current = rights.known ? rights : null;
    if (!left) return;
    if (panel.isOpen()) panel.close();
    if (!saidInPlace) toast?.show({ message: i18next.t("navigation.pageWithdrawn") });
  });
}

/**
 * Whether what is drawn was opened by the rights held before, and by these no more.
 *
 * NEVER A PAGE MERELY GONE TO: one the account did not open is asked of both rights alike, and answers no to both.
 *
 * @param before The rights of the last drawing; null before the account was read, and once it is signed out.
 * @param now The rights.
 * @param opens Whether rights open what is drawn.
 * @returns True when a right took it away.
 */
export function withdrawnWith(
  before: Rights | null, now: Rights & { known: boolean }, opens: (rights: Rights) => boolean,
): boolean {
  return before !== null && now.known && opens(before) && !opens(now);
}
