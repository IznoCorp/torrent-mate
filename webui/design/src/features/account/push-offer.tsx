// THE OFFER OF NOTIFICATIONS, at the opening of the installed application — who gets it and
// when is `push-offer-state.ts`'s.
//
// THE BROWSER IS ASKED ONLY BY THE TAP. A permission asked with no gesture is refused by iOS
// and, elsewhere, answered by reflex: and a browser asks once. So the card says what it is
// for, and « Activer » is the gesture. What it does is Profil's own act (`enablePush`), the
// configuration read before the card is drawn, since a read inside the press loses the gesture.
//
// EACH END IS SAID: taken, refused, closed without an answer, not completed — and the way back,
// which is Profil's line.
import { useEffect, useState, type ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { alreadyInstalled } from "../../app/install-state";
import { toast } from "../../lib/shell-doors";
import { store, useStoreContent } from "../../lib/store-access";
import { actionButton, offerActions, offerBar, offerCard, offerText, offerTitle } from "../../ui/variants";
import { deviceSupport, enablePush, lineSupport, type ServedPushConfiguration } from "./push-device";
import { atRest, canBeAsked, markPushOffered, OFFER_AFTER_MILLISECONDS, OFFER_RETRY_MILLISECONDS, wasOfferedPush } from "./push-offer-state";
import { usePreferences, usePushConfiguration } from "./push-queries";
import { useAccount } from "./queries";
import { onceAGesture } from "../../lib/one-gesture";

/**
 * The offer, or nothing: for a device that cannot be asked, nothing is even read.
 *
 * @returns The offer.
 */
export function PushOffer(): ReactElement | null {
  const account = useAccount().data?.id;
  // READ ONCE FOR AN OPENING: the permission moves only by this offer, or by Profil's line.
  const [askable] = useState(() => canBeAsked(alreadyInstalled(), deviceSupport()));
  if (!askable || account === undefined) return null;
  return <Offer key={account} account={account} />;
}

/** The offer for one account: it waits for its moment, then asks. */
function Offer({ account }: { account: string }): ReactElement | null {
  const [wanted] = useState(() => !wasOfferedPush(account));
  const web = usePushConfiguration(wanted).data?.web;
  const types = usePreferences(wanted).data?.preferences.length ?? 0;
  const [shown, setShown] = useState(false);
  const ready = wanted && web != null && types > 0;

  useEffect(() => {
    if (!ready || shown) return undefined;
    let timer: ReturnType<typeof setTimeout>;
    const look = (): void => {
      // PROFIL MAY HAVE SETTLED IT MEANWHILE: a permission given or refused there is asked no more.
      if (deviceSupport() !== "unasked") return;
      if (!atRest(store.read().state)) {
        timer = setTimeout(look, OFFER_RETRY_MILLISECONDS);
        return;
      }
      markPushOffered(account);
      setShown(true);
    };
    timer = setTimeout(look, OFFER_AFTER_MILLISECONDS);
    return () => clearTimeout(timer);
  }, [ready, shown, account]);

  // UNDER A LAYER IT IS NOT DRAWN: it waits for the page to come back.
  const covered = useStoreContent(({ state }) => Boolean(state.panelOpen || state.dialogOpen || state.drawerOpen));
  if (!shown || web == null || covered) return null;
  return <OfferCard web={web} account={account} onEnd={(said) => {
    setShown(false);
    toast?.show({ message: said });
  }} />;
}

/**
 * The card.
 *
 * @param props.web The served configuration, already read.
 * @param props.account The signed-in account's id.
 * @param props.onEnd The offer is over, with what is said of it.
 * @returns The card.
 */
export function OfferCard({ web, account, onEnd }: {
  web: ServedPushConfiguration;
  account: string;
  onEnd: (said: string) => void;
}): ReactElement {
  const { t } = useTranslation();
  const [asking, setAsking] = useState(false);
  const [failed, setFailed] = useState(false);

  function enable(): Promise<void> {
    setAsking(true);
    setFailed(false);
    // CALLED FROM THE PRESS, before any await: iOS grants the permission only inside the gesture.
    return enablePush(web, account)
      .then((outcome) => {
        // A PROMPT CLOSED WITHOUT AN ANSWER refuses nothing: the permission can still be asked.
        const left = lineSupport(web, deviceSupport(), outcome === "granted");
        onEnd(t(`shell.pushOffer.${outcome === "granted" ? "granted" : left === "unasked" ? "unanswered" : "denied"}`));
      })
      .catch(() => {
        setFailed(true);
        setAsking(false);
      });
  }

  return (
    <div className={offerBar()} role="region" aria-label={t("shell.pushOffer.region")} data-part="push-offer">
      <div className={offerCard()}>
        <p className={offerTitle()}>{t("shell.pushOffer.title")}</p>
        <p className={offerText()} role={failed ? "alert" : undefined}>
          {t(failed ? "screens.accountPage.notifications.device.failed" : "shell.pushOffer.text")}
        </p>
        <div className={offerActions()}>
          <button className={actionButton({ kind: "panelAction" })} data-part="push-offer/no" disabled={asking}
            onClick={() => onEnd(t("shell.pushOffer.declined"))}>
            {t("shell.pushOffer.no")}
          </button>
          <button className={actionButton({ kind: "panelAction", tone: "primary" })} data-part="push-offer/yes" disabled={asking}
            onClick={() => void onceAGesture("push-enable", enable)}>
            {t(asking ? "screens.accountPage.notifications.device.enabling" : failed ? "shell.pushOffer.again" : "shell.pushOffer.yes")}
          </button>
        </div>
      </div>
    </div>
  );
}
