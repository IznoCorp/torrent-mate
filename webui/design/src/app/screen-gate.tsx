// A screen opened by its address is held to the right of the page it hangs under.
//
// THE PAGES ARE GATED IN `page-host.tsx`; a screen route drew itself to any account. Opened by its address by an
// account without the right, its reads answered 403 and it reported a failed read — a breakdown said of what is a
// reservation. The gate draws what the page itself would: the reserved place that names the right, or the
// not-found page where the page is absent for that account. Nothing is read before the account is known.
import type { ComponentType, ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { useRights } from "../lib/account";
import { useEngineDrawing } from "../lib/engine-drawing";
import { bridge } from "../lib/shell-doors";
import { Icon } from "../ui/icon";
import { backAction, body, screen, screenBar, scrollport } from "../ui/variants";
import { opensFor, rowFor } from "./navigation";
import { NotFoundPage } from "./not-found";
import { ReservedPlace } from "./reserved-place";

/**
 * What stands in a screen's place for an account that does not open its page.
 *
 * @param props.page The page the screen hangs under.
 * @returns The screen's frame, holding the reserved place or the not-found page.
 */
function ScreenRefused({ page }: { page: string }): ReactElement {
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
        <div className={body()} data-part="surface/body" data-region="screen-refused/body">
          {row !== undefined && row.lacking === "reserved" ? <ReservedPlace row={row} /> : <NotFoundPage />}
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
 * @returns True when the page asks no right, or the account holds one it asks.
 */
export function screenOpens(page: string, rights: ReturnType<typeof useRights>): boolean {
  const row = rowFor(page);
  return row === undefined || opensFor(row, rights);
}

/**
 * A screen held to its page's right.
 *
 * @param pageOf The page the screen hangs under, read where it is drawn (a screen may hang under one page or
 *     another by its address).
 * @param Screen The screen.
 * @returns The component a route draws.
 */
export function gatedScreen(pageOf: () => string, Screen: ComponentType): () => ReactElement | null {
  return function GatedScreen(): ReactElement | null {
    const rights = useRights();
    const page = pageOf();
    if (!rights.known && rowFor(page)?.opens !== undefined) return null;
    return screenOpens(page, rights) ? <Screen /> : <ScreenRefused page={page} />;
  };
}
