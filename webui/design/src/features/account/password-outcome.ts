// What became of a provisional password sent, for whoever is no longer in front of its form.
//
// THE FORM SAYS IT IN THE PANEL, under its button. A panel closed before the answer said nothing to anybody, and neither
// did a page loaded again: an Admin did not know which password to give (dev, 2026-12-29). A PASSWORD IS NEVER KEPT ON THE
// DEVICE, so the ask cannot be made again to read its answer: a page left before it says that nothing tells, and what to
// do.
import i18next from "i18next";
import { askedOutcomes, keepAsked, sayAsked, takeAsked } from "../../lib/asked-outcomes";

/** What a password's ask is kept under. */
const keyOf = (account: string): string => `password:${account}`;

/**
 * Follows a provisional password just sent.
 *
 * @param account The account's id.
 * @param name Its name.
 * @returns Called at the answer: with what to say when its panel is gone, or null when the panel says it.
 */
export function passwordAsked(account: string, name: string): (words: string | null) => void {
  const key = keyOf(account);
  keepAsked(key, { kind: "password", title: name });
  const left = () => keepAsked(key, { kind: "password", title: name, left: true });
  globalThis.addEventListener?.("pagehide", left);
  return (words) => {
    globalThis.removeEventListener?.("pagehide", left);
    if (words === null) takeAsked(key);
    else sayAsked(key, () => words);
  };
}

/** Says, on arrival, each password whose page was left before its answer. */
export function resumeAskedPasswords(): void {
  for (const [key, asked] of Object.entries(askedOutcomes()))
    if (asked.kind === "password" && asked.left === true)
      sayAsked(key, () => i18next.t("screens.accounts.reset.unknown", { name: asked.title }));
}
