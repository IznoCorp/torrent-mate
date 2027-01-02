// A screen opened by its address is held to the right of the page it hangs under.
//
// THE PAGES ARE GATED IN `page-host.tsx`; a screen route drew itself to any account. Opened by its address by an
// account without the right, its reads answered 403 and it reported a failed read. The gate answers as an address
// nobody serves (product-intent § 17), with the way to a page the account opens. Nothing is read before the account is
// known.
//
// A SCREEN MAY ASK FOR MORE THAN ITS PAGE: Acquisition opens to whoever sees the others' requests, and adding a title
// is asking for a medium.
import { useRemoteEverReady } from "../lib/remote-offered";
import { useState, type ComponentType, type ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { useRights } from "../lib/account";
import { useDay } from "../lib/day-turn";
import { useEngineDrawing } from "../lib/engine-drawing";
import { bridge } from "../lib/shell-doors";
import { Icon } from "../ui/icon";
import { backAction, body, screen, screenBar, scrollport } from "../ui/variants";
import type { Right, Rights } from "../lib/rights";
import { opensFor, rowFor } from "./navigation";
import { NotFoundPage } from "./not-found";
import { useWithdrawal } from "./withdrawal";

/**
 * What stands in a screen's place for an account that does not open its page.
 *
 * @returns The screen's frame, holding what an address nobody serves answers.
 */
function ScreenRefused(): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  return (
    <section className={screen({ open: true })} data-part="screen" data-open="" data-key="not-found">
      <div className={screenBar()} data-part="screen/bar">
        <button className={backAction()} data-part="screen/back" onClick={() => bridge.back()}>
          <Icon paths={icons.left} />
          {t("screens.releases.back")}
        </button>
      </div>
      <div className={scrollport()} data-part="viewport">
        <div className={body()} data-part="surface/body">
          <NotFoundPage />
        </div>
      </div>
    </section>
  );
}

/**
 * Whether an account opens the screens of a page.
 *
 * @param page The page id.
 * @param rights What the account may do.
 * @param asks The rights the screen itself asks, any of them, when they are not its page's.
 * @returns True when nothing is asked, or the account holds one of the rights asked.
 */
export function screenOpens(page: string, rights: Rights, asks?: Right[]): boolean {
  if (asks !== undefined) return rights.holdsAny(asks);
  const row = rowFor(page);
  return row === undefined || opensFor(row, rights);
}

/**
 * A screen held to its page's right.
 *
 * @param pageOf The page the screen hangs under, read where it is drawn (a screen may hang under one page or
 *     another by its address).
 * @param Screen The screen.
 * @param asks The rights the screen itself asks, any of them, when they are not its page's.
 * @param Withdrawn What says so where the right is taken away while the screen is open; without it, the screen
 *     then answers as for any account that does not open it.
 * @returns The component a route draws.
 */
export function gatedScreen(
  pageOf: () => string, Screen: ComponentType, asks?: Right[], Withdrawn?: ComponentType,
): () => ReactElement | null {
  return function GatedScreen(): ReactElement | null {
    const [wasOpen, setWasOpen] = useState(false);
    const rights = useRights();
    const everReady = useRemoteEverReady();
    useDay();
    const page = pageOf();
    useWithdrawal((held) => screenOpens(page, held, asks), Withdrawn !== undefined);
    const row = rowFor(page);
    if (!rights.known && row?.opens !== undefined) return null;
    if (everReady === undefined && row?.alsoOpens && !opensFor(row, rights)) return null;
    const opens = screenOpens(page, rights, asks);
    if (opens && rights.known && !wasOpen) setWasOpen(true);
    if (opens) return <Screen />;
    return wasOpen && Withdrawn ? <Withdrawn /> : <ScreenRefused />;
  };
}
