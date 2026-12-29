// A LOCAL account's provisional password, as its panel in « Comptes » offers to
// set it again — a forgotten password replaced by an Admin, which the account
// then changes in Profil (the operator, 2026-10-03: « A »).
//
// DRAWN ON A LOCAL ACCOUNT'S PANEL ONLY (`roster-panels.ts`): the Plex owner's
// fallback password changes by a command on the server, and a Plex-linked
// account holds none.
//
// ITS OWN FORM, with its outcome said inside the panel rather than in a toast
// that leaves: the Admin must read that the password is set before telling it
// to the account's holder. Sent now or not at all (`send-now.ts`), and the
// refusal said from `fr.json` by its code (gap G-1). THE PASSWORD POLICY (the
// operator, 2026-10-04) is said under the field, and a password breaking it is
// said before anything is asked.
import { useEffect, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { PASSWORD_MINIMUM, passwordShortfall } from "../../lib/password-policy";
import { useFlights, fly, IN_FLIGHT } from "../../lib/acts-in-flight";
import { panel } from "../../lib/shell-doors";
import { neverHeldWords } from "../../lib/unsent-words";
import { registerBlock, type PanelBlockMap } from "../../ui/panel/contract";
import { actionButton, guidance, surfaceError } from "../../ui/variants";
import { passwordAsked } from "./password-outcome";
import { ROSTER_CHANGE } from "./roster-change";
import { sendNow } from "./send-now";
import { accountField, accountForm, accountSaid } from "./variants";

declare module "../../ui/panel/contract" {
  interface PanelBlockMap {
    accountPassword: { account: string; name: string };
  }
}

/** What the form's last send became: nothing sent yet, set, or refused with its words. */
type Outcome = { kind: "rest" } | { kind: "set" } | { kind: "refused"; words: string };

/**
 * The field and the act that set a local account's provisional password.
 *
 * @param props The block: the account's id and its name.
 * @returns The form.
 */
function AccountPasswordBlock({ block }: { block: { type: "accountPassword" } & PanelBlockMap["accountPassword"] }) {
  const { t } = useTranslation();
  const [outcome, setOutcome] = useState<Outcome>({ kind: "rest" });
  // ONE CHANGE OF THE ROSTER AT A TIME: while this password leaves, the role buttons beside it wait, and while a
  // role is being given this form does.
  const flight = useFlights().get(ROSTER_CHANGE);
  const sending = flight === `account-password:${block.account}`;

  // THE PANEL MAY BE LEFT BEFORE THE ANSWER: its line then says nothing to anybody, and a message does.
  const shown = useRef(true);
  useEffect(() => {
    shown.current = true;
    return () => void (shown.current = false);
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    const form = event.currentTarget;
    const password = String(new FormData(form).get("provisionalPassword") ?? "");
    const shortfall = password ? passwordShortfall(password) : undefined;
    if (shortfall !== undefined)
      return setOutcome({ kind: "refused", words: t(`refusals.${shortfall}`, { minimum: PASSWORD_MINIMUM }) });
    const flown = fly(ROSTER_CHANGE, `account-password:${block.account}`, async () => {
      setOutcome({ kind: "rest" });
      const answered = passwordAsked(block.account, block.name);
      const problem = await sendNow("POST", `/api/v1/accounts/${encodeURIComponent(block.account)}/password`, { password });
      const words = problem === null ? null : neverHeldWords(problem, "screens.accounts.reset.refused");
      answered(shown.current ? null : words ?? t("screens.accounts.reset.done", { name: block.name }));
      if (words !== null) return setOutcome({ kind: "refused", words });
      form.reset();
      setOutcome({ kind: "set" });
    });
    // THE ROLES ARE THE DESCRIPTOR'S: drawn again at the departure and at the answer, they read the flight.
    panel?.redraw();
    if ((await flown) !== IN_FLIGHT) panel?.redraw();
  }

  return (
    <form
      className={accountForm()}
      data-part="accounts/password-reset"
      // NEVER `data-account`: that is the avatar's verb, and a tap anywhere in the form opened the reader's own panel.
      data-account-id={block.account}
      onSubmit={(event) => void submit(event)}
      noValidate
    >
      <label>
        {t("screens.accounts.reset.field")}
        <input className={accountField()} name="provisionalPassword" type="password" autoComplete="new-password" required />
      </label>
      <p className={guidance()} data-part="accounts/password-rule">{t("common.passwordRule", { minimum: PASSWORD_MINIMUM })}</p>
      <button
        className={actionButton({ kind: "cardFoot", tone: "solid" })}
        type="submit"
        data-part="accounts/password-reset-submit"
        disabled={flight !== undefined}
        aria-busy={sending || undefined}
      >
        {t(sending ? "screens.accounts.reset.sending" : "screens.accounts.reset.submit")}
      </button>
      {/* WHAT BECAME OF IT STANDS UNDER THE BUTTON, in a place kept from the opening: the panel is anchored at the
          bottom of a phone, so a line that appears anywhere moves the button, and the next tap falls on a role. */}
      <div className={accountSaid()} role="status" data-part="accounts/password-reset-said">
        {outcome.kind === "refused" ? (
          <p className={surfaceError({ tone: "danger" })} data-part="accounts/password-reset-refusal">{outcome.words}</p>
        ) : (
          <p className={guidance()} data-part={outcome.kind === "set" ? "accounts/password-reset-done" : "accounts/password-reset-hint"}>
            {outcome.kind === "set" ? t("screens.accounts.reset.done", { name: block.name }) : t("screens.accounts.reset.hint")}
          </p>
        )}
      </div>
    </form>
  );
}

// KEYED BY THE ACCOUNT: the panel reuses its nodes from one account to the next,
// and a typed password or an outcome must never follow the reader.
registerBlock("accountPassword", (block) => <AccountPasswordBlock key={block.account} block={block} />);
