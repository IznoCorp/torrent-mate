// « Nouveau compte » — an account's creation page, over « Comptes » (the
// operator, 2026-10-04: « Créer un nouveau compte devrait avoir sa propre page
// avec formulaire et validation aussi »).
//
// EVERY FIELD STARTS EMPTY, the role included: nothing is chosen for the
// manager. A name, a MANDATORY e-mail (§ 17) and a role are required, each said
// at its field once typed into — never on a mere blur, which moves nothing — and
// Create stays closed until they hold. The
// PROVISIONAL password (the operator, 2026-10-03: « A ») is a local account's:
// whether the e-mail is a user of the managed Plex server — linked, signing in
// by Plex, its password ignored — is the server's to know, so its rules are the
// server's refusals, said under the password field in `fr.json`'s words. THE
// PASSWORD POLICY (the operator, 2026-10-04) is said under the field before
// anything is typed, and a typed password breaking it is said there at once.
//
// SENT NOW OR NOT AT ALL (`send-now.ts`): the body carries a password.
import { useState, type ReactElement } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { accountsQuery, roleLabel } from "../../lib/account";
import { refusalCode } from "../../lib/refusal";
import { useDraftSaid, useScreenDraft } from "../../lib/screen-draft";
import { neverHeldWords } from "../../lib/unsent-words";
import { bypassesRights } from "../../lib/rights";
import { PASSWORD_MINIMUM, passwordShortfall } from "../../lib/password-policy";
import { CreationForm, CreationScreen, Field } from "../../ui/creation-form";
import { emptyNote, formControl, surfaceError } from "../../ui/variants";
import { leaveCreated } from "./created";
import { useAccount, useRights } from "./queries";
import { withinReach } from "./roster-panels";
import { sendNow } from "./send-now";

/** The screen's key: its `data-key`, and its body's region. */
const KEY = "account-create";

/** The screen's address: what its draft is kept under. */
const ADDRESS = "/accounts/new";

/** The form's fields. */
type FieldName = "name" | "email" | "role" | "password";

/**
 * What the form holds unsent. It outlives the screen (`lib/screen-draft.ts`): « Retour » asks what becomes of it.
 *
 * THE PASSWORD IS NEVER IN IT, only that one was typed: a draft lasts as long as the document, and a password as long
 * as the field that shows it.
 */
type Draft = {
  name: string;
  email: string;
  role: string;
  passwordTyped: boolean;
  touched: readonly FieldName[];
};
const EMPTY: Draft = { name: "", email: "", role: "", passwordTyped: false, touched: [] };

/** Which field each refusal the server answers belongs to. */
const FIELD_OF: Readonly<Record<string, FieldName>> = {
  "account.email_invalid": "email",
  "account.email_taken": "email",
  "password.required": "password",
  "password.too_short": "password",
  "password.too_weak": "password",
  "account.admin_owner_only": "role",
  "role.unknown": "role",
  "role.escalation": "role",
};

/**
 * Whether a typed e-mail reads as one: something, an at sign, something, no space.
 *
 * @param typed The e-mail typed.
 * @returns True when it does.
 */
export function readsAsEmail(typed: string): boolean {
  return /^[^\s@]+@[^\s@]+$/.test(typed.trim());
}

/**
 * « Nouveau compte »' screen: an account's creation form, every field empty.
 *
 * @returns The form, or the reserved note when the viewer lacks `accounts.manage`.
 */
export function AccountCreateScreen(): ReactElement {
  const { t } = useTranslation();
  const rights = useRights();
  return (
    <CreationScreen screenKey={KEY} title={t("screens.accounts.accountCreate.title")} back={t("screens.accounts.back")}>
      {/* THE FORM IS MOUNTED WHILE THE RIGHT IS READ, and unmounted with it: a session that ends empties what was read,
          and the password typed goes with the form that held it. */}
      {rights.holds("accounts.manage") ? <AccountForm /> : (
        <p className={emptyNote()} data-part="access/reserved" data-right="accounts.manage">
          {t("access.reservedBody", { right: t("access.rights.accounts.manage") })}
        </p>
      )}
    </CreationScreen>
  );
}

/**
 * The account's form, over what is typed in it.
 *
 * @returns The form.
 */
function AccountForm(): ReactElement {
  const { t } = useTranslation();
  const client = useQueryClient();
  const { data: roster } = useQuery(accountsQuery);
  const { data: manager } = useAccount();
  const [draft, setDraft] = useScreenDraft(ADDRESS, EMPTY);
  const [password, setPassword] = useState("");
  const values: Record<FieldName, string> = {
    // A DRAFT DROPPED TAKES THE PASSWORD WITH IT: a sign-out forgets the first.
    name: draft.name, email: draft.email, role: draft.role, password: draft.passwordTyped ? password : "",
  };
  const [sending, setSending] = useState(false);
  const [refusal, setRefusal] = useState<{ field: FieldName | null; words: string } | null>(null);
  useDraftSaid(ADDRESS, {
    nameKey: "screens.accounts.accountCreate.title",
    waiting: Object.values(values).filter((value) => value.trim() !== "").length,
  });

  // NEVER ADMIN HERE: an account is promoted from its panel, by an Admin.
  const roles = (roster?.roles ?? []).filter((role) => !bypassesRights(role));
  const typed = { name: values.name.trim(), email: values.email.trim(), role: values.role };
  const shortfall = values.password ? passwordShortfall(values.password) : undefined;
  // WHAT THE CLIENT KNOWS IS SAID BEFORE ANYTHING IS ASKED, once the field was touched.
  const own: Record<FieldName, string | null> = {
    name: typed.name ? null : t("screens.accounts.accountCreate.nameRequired"),
    email: !typed.email ? t("screens.accounts.emailRequired") : readsAsEmail(typed.email) ? null : t("refusals.account.email_invalid"),
    role: typed.role ? null : t("screens.accounts.accountCreate.roleRequired"),
    password: shortfall === undefined ? null : t(`refusals.${shortfall}`, { minimum: PASSWORD_MINIMUM }),
  };
  const errorOf = (field: FieldName): string | null =>
    (draft.touched.includes(field) ? own[field] : null) ?? (refusal?.field === field ? refusal.words : null)
    // THE SCREEN LEFT AND COME BACK TO kept the other fields and not this one: an account would be asked without it.
    ?? (field === "password" && draft.passwordTyped && values.password === ""
      ? t("screens.accounts.accountCreate.passwordAgain") : null);
  const valid = own.name === null && own.email === null && own.role === null && own.password === null
    && roster !== undefined;

  /** Writes what was typed into one field, and forgets the refusal that field carried. */
  function type(field: FieldName, value: string): void {
    const touched = draft.touched.includes(field) ? draft.touched : [...draft.touched, field];
    if (field === "password") {
      setPassword(value);
      setDraft({ ...draft, touched, passwordTyped: value !== "" });
    } else setDraft({ ...draft, touched, [field]: value });
    if (refusal?.field === field) setRefusal(null);
  }

  async function create(): Promise<void> {
    setSending(true);
    setRefusal(null);
    const problem = await sendNow("POST", "/api/v1/accounts", { ...typed, password: values.password });
    // THE BUTTON STAYS BUSY until the page is left: given back while the list was read again, it created twice.
    if (problem === null) return leaveCreated(client, ADDRESS, t("screens.accounts.accountCreate.done", { name: typed.name }));
    setSending(false);
    // A REFUSAL SAYS WHY, AT ITS FIELD, in `fr.json`'s words for its code (gap G-1).
    const code = refusalCode(problem);
    setRefusal({ field: code === undefined ? null : FIELD_OF[code] ?? null, words: neverHeldWords(problem, "screens.accounts.createRefused") });
  }

  /** The attributes every control carries: its name, its state, what describes it. */
  const control = (field: FieldName, required: boolean) => ({
    className: formControl({ invalid: errorOf(field) !== null }),
    id: `creation-${field}`,
    name: field,
    "data-part": `account-create/${field}`,
    value: values[field],
    "aria-required": required,
    "aria-invalid": errorOf(field) !== null,
    "aria-describedby": errorOf(field) !== null ? `creation-${field}-error` : undefined,
  });
  const required = t("screens.accounts.required");

  return (
    <CreationForm onSubmit={() => void create()} valid={valid} sending={sending}
      act={t("screens.accounts.create")} sendingAct={t("screens.accounts.creating")}>
      <Field name="name" label={t("screens.accounts.name")} required requiredWords={required} error={errorOf("name")}>
        <input {...control("name", true)} autoComplete="off" onChange={(event) => type("name", event.currentTarget.value)} />
      </Field>
      <Field name="email" label={t("screens.accounts.accountCreate.email")} required requiredWords={required}
        error={errorOf("email")}>
        <input {...control("email", true)} type="email" inputMode="email" autoComplete="off"
          onChange={(event) => type("email", event.currentTarget.value)} />
      </Field>
      <Field name="role" label={t("screens.accounts.initialRole")} required requiredWords={required} error={errorOf("role")}>
        <select {...control("role", true)} onChange={(event) => type("role", event.currentTarget.value)}>
          <option value="" disabled>{t("screens.accounts.accountCreate.chooseRole")}</option>
          {/* GREYED, NEVER OFFERED, where the manager may not give it — the
              account panel's own rule for the same choice (round 9 Q14 = A). */}
          {roles.map((role) => (
            <option key={role.id} value={role.id} disabled={!withinReach(role.rights, manager)}>{roleLabel(role)}</option>
          ))}
        </select>
      </Field>
      <Field name="password" label={t("screens.accounts.provisionalPassword")} required={false} requiredWords={required}
        error={errorOf("password")}
        hint={`${t("common.passwordRule", { minimum: PASSWORD_MINIMUM })} ${t("screens.accounts.plexHint")}`}>
        <input {...control("password", false)} type="password" autoComplete="new-password"
          onChange={(event) => type("password", event.currentTarget.value)} />
      </Field>
      {refusal !== null && refusal.field === null ? (
        <p className={surfaceError({ tone: "danger" })} role="alert" data-part="account-create/refusal">{refusal.words}</p>
      ) : null}
    </CreationForm>
  );
}
