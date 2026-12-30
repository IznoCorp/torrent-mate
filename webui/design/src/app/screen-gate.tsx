// A screen opened by its address is held to the right of the page it hangs under.
//
// THE PAGES ARE GATED IN `page-host.tsx`; a screen route drew itself to any account. Opened by its address by an
// account without the right, its reads answered 403 and it reported a failed read — a breakdown said of what is a
// reservation. The gate draws the reserved place, which names the right: an address typed or followed exists, and
// « this address leads nowhere » would deny it. Nothing is read before the account is known.
//
// A SCREEN MAY ASK FOR MORE THAN ITS PAGE: Acquisition opens to whoever sees the others' requests, and adding a title
// is asking for a medium.
import type { ComponentType, ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { useRights } from "../lib/account";
import { useDay } from "../lib/day-turn";
import { useEngineDrawing } from "../lib/engine-drawing";
import { bridge } from "../lib/shell-doors";
import { Icon } from "../ui/icon";
import { backAction, body, screen, screenBar, scrollport } from "../ui/variants";
import type { Right } from "../lib/rights";
import { opensFor, rowFor } from "./navigation";
import { NotFoundPage } from "./not-found";
import { ReservedPlace } from "./reserved-place";

/**
 * What stands in a screen's place for an account that does not open its page.
 *
 * @param props.page The page the screen hangs under.
 * @param props.asks The rights the screen asks, any of them, when they are not its page's.
 * @returns The screen's frame, holding the reserved place.
 */
function ScreenRefused({ page, asks }: { page: string; asks?: Right[] }): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const row = rowFor(page);
  return (
    <section className={screen({ open: true })} data-part="screen" data-open="" data-key={`refused:${page}`}>
      <div className={screenBar()} data-part="screen/bar">
        <button className={backAction()} data-part="screen/back" onClick={() => bridge.back()}>
          <Icon paths={icons.left} />
          {t("screens.releases.back")}
        </button>
      </div>
      <div className={scrollport()} data-part="viewport">
        <div className={body()} data-part="surface/body">
          {row !== undefined ? <ReservedPlace row={{ labelKey: row.labelKey, opens: asks ?? row.opens }} /> : <NotFoundPage />}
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
export function screenOpens(page: string, rights: ReturnType<typeof useRights>, asks?: Right[]): boolean {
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
 * @returns The component a route draws.
 */
export function gatedScreen(pageOf: () => string, Screen: ComponentType, asks?: Right[]): () => ReactElement | null {
  return function GatedScreen(): ReactElement | null {
    const rights = useRights();
    useDay();
    const page = pageOf();
    if (!rights.known && rowFor(page)?.opens !== undefined) return null;
    return screenOpens(page, rights, asks) ? <Screen /> : <ScreenRefused page={page} asks={asks} />;
  };
}
