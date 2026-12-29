// design/src/features/account/page.tsx
// « Profil et préférences » — the account surface the user menu points at. It
// draws what EXISTS: one identity, one session, and the way that session ends.
//
// THE CONNECTED ACCOUNT AND ITS PREFERENCES, for everyone (ruling 14): its
// role's NAME — shown, never compared (ruling 20) — what it can do and why not
// the rest, and how it signs in. The other accounts left for « Comptes ».
//
// HOW IT SIGNS IN IS THE ACCOUNT'S OWN FACT (the operator, 2026-10-03): every
// login is its e-mail; the Plex owner's fallback password changes on the server
// only, a Plex-linked account holds none, and a LOCAL account changes its own
// password here.
import { useTranslation } from "react-i18next";
import { useAccount, useRights } from "./queries";
import { roleLabel } from "../../lib/account";
import { PasswordSection } from "./password-section";
import { RIGHTS, bypassesRights } from "../../lib/rights";
import { useCallback, useState, type ReactElement } from "react";
import { FactRows, type FactRow } from "../../ui/fact-rows";
import { actionButton, factList, guidance, sectionHeading } from "../../ui/variants";
import { NotificationsSection } from "./notifications-section";
import { InstallSection } from "./install-section";
import { LanguageSection } from "./language-section";
import { SessionsSection, useSessionsRead } from "./sessions-section";
import { useDrawnUnder } from "./late-blocks";
import { usePreferences } from "./push-queries";
import { AwaitedRoom } from "../../ui/state-surfaces";
import { useFlights } from "../../lib/acts-in-flight";
import { SIGN_OUT } from "../../lib/sign-out-act";

export function AccountPage(): ReactElement | null {
  const { t } = useTranslation();
  // THE SIGN-OUT IS UNDER WAY (`app/entry.ts`): its button says so until the gate comes up.
  const leaving = useFlights().has(SIGN_OUT);
  // FROM THE CACHE (invariant 4).
  const { data: ACCOUNT } = useAccount();
  const rights = useRights();
  // THE BUTTONS UNDER LATE BLOCKS WAIT FOR THEM (`late-blocks.ts`): « Mettre fin » for the notifications, « Tout marquer
  // comme lu » and « Se déconnecter » for the sessions and the notices too. An account offered no type has no device line.
  const preferences = usePreferences();
  const [deviceKnown, setDeviceKnown] = useState(false);
  const onDeviceKnown = useCallback(() => setDeviceKnown(true), []);
  const notified = !preferences.isPending && (deviceKnown || !preferences.data?.preferences.length);
  const read = useSessionsRead();
  const underNotifications = useDrawnUnder(notified);
  const underAll = useDrawnUnder(notified && read);
  if (!ACCOUNT) return null;
  // WHAT THIS ACCOUNT CAN DO, from the model (R-L18-z): the rights held, then,
  // for each one lacking, the reason and who holds it by default — the same
  // sentences a reserved page says.
  const held = RIGHTS.filter((right) => rights.holds(right));
  const lacking = RIGHTS.filter((right) => !rights.holds(right));
  // THE CONFIGURATION'S ACCOUNT IS THE ADMIN'S: its name comes from
  // `web.username`. Any other account is the roster's, named in « Comptes »,
  // and that line would be false for it (the reader's L18 round).
  const fromConfiguration = bypassesRights(ACCOUNT.role);
  const facts = (rows: FactRow[]) => (
    <ol className={factList()} data-part="flux">
      <FactRows rows={rows} />
    </ol>
  );
  return (
    <>

      <h2 className={sectionHeading()} data-part="heading">{t("screens.accountPage.you")}</h2>
      {facts([
        {
          label: t("screens.accountPage.identifier"),
          value: ACCOUNT.name,
          ...(fromConfiguration ? { fact: "web.username", secondaryLine: t("screens.accountPage.identifierSub") } : {}),
        },
        {
          label: t("screens.accountPage.address"),
          value: ACCOUNT.email,
          secondaryLine: t("screens.accountPage.addressSub"),
        },
        {
          label: t("screens.accountPage.role"),
          value: roleLabel(ACCOUNT.role),
          secondaryLine: t("screens.accountPage.roleSub"),
          part: "profile/role",
        },
        {
          label: t("screens.accountPage.signIn"),
          value: t(`screens.accountPage.signInKind.${ACCOUNT.signInKind}.value`),
          secondaryLine: t(`screens.accountPage.signInKind.${ACCOUNT.signInKind}.line`),
          part: "profile/sign-in",
        },
      ])}

      {ACCOUNT.signInKind === "local" ? <PasswordSection /> : null}

      <h2 className={sectionHeading()} data-part="heading">{t("screens.accountPage.can")}</h2>
      {/* A HELD RIGHT SAYS SO in its chip — never an empty « — » — and a
          role that holds none says « aucun » rather than an empty frame. */}
      {held.length ? facts(held.map((right) => ({
        label: t(`access.rights.${right}`),
        value: t("screens.accountPage.held"),
        tone: "success",
        part: "profile/right-held",
      }))) : <p className={guidance()} data-part="profile/no-right">{t("screens.accountPage.noRight")}</p>}
      {lacking.length ? (
        <>
          <h2 className={sectionHeading()} data-part="heading">{t("screens.accountPage.cannot")}</h2>
          {facts(lacking.map((right) => ({
            label: t(`access.rights.${right}`),
            secondaryLine: rights.forbidden.includes(right)
              ? t("screens.accountPage.forbiddenHere")
              : t(`access.holders.${right}`),
            part: "profile/right-lacking",
          })))}
        </>
      ) : null}

      <LanguageSection />

      <NotificationsSection onDeviceKnown={onDeviceKnown} />

      <InstallSection />

      <SessionsSection still={underNotifications} landed={underAll} />

      <h2 className={sectionHeading()} data-part="heading">{t("screens.accountPage.session")}</h2>
      {facts([
        {
          label: t("screens.accountPage.duration"),
          value: t("screens.accountPage.durationValue"),
          fact: "web.session_idle_days",
          secondaryLine: t("screens.accountPage.durationSub"),
        },
        {
          label: t("screens.accountPage.transport"),
          value: t("screens.accountPage.transportValue"),
          fact: "web.cookie_secure",
          secondaryLine: t("screens.accountPage.transportSub"),
        },
        {
          label: t("screens.accountPage.where"),
          value: t("screens.accountPage.whereValue"),
          secondaryLine: t("screens.accountPage.whereSub"),
        },
      ])}
      {underAll ? (
        <button className={actionButton({ kind: "cardFoot" })} data-part="card/foot" data-signout="1"
          disabled={leaving} aria-busy={leaving || undefined}>
          {t(leaving ? "screens.accountPage.signingOut" : "screens.accountPage.signOut")}
        </button>
      ) : (
        <AwaitedRoom><div className={actionButton({ kind: "cardFoot" })}>{t("screens.accountPage.signOut")}</div></AwaitedRoom>
      )}

    </>
  );
}
