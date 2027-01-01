// design/src/app/page-host.tsx
// The PAGE host — the machinery a page needs and a screen never did.
//
// Every surface migrated before the pages is an overlay SCREEN: it has its own
// path, and it renders inside the React root `#shell`, which sits beside
// `.stage`. A PAGE has no address of its own. `/` stays the pages' route with
// its legacy query (`?page=&rub=`), the legacy parser keeps owning it, and a
// page's markup has to land inside `#view` — where the stylesheet
// and the document-level click delegation both expect it.
//
// So the shell PORTALS into the legacy `#view`, and the fragment writes there
// for no page at all: every page in `app/navigation.ts` carries a component and
// none carries a renderer. Everything else `render()` does still runs, because
// the bar, the nav and the save bar are shared furniture.
//
// NOTHING IS HANDED OVER. The engine writes `#view` nowhere, so the container
// is React's whole: no other writer can detach the portal's children under it.
import { useRemoteEverReady } from "../lib/remote-offered";
import { useLayoutEffect } from "react";
import type { ReactElement } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";
import { useUiState } from "../lib/store-access";
import { NOT_FOUND_ROW, opensFor, rowFor } from "./navigation";
import { NotFoundPage } from "./not-found";
import { CeilingNotice } from "./ceiling-notice";
import { useAccount, useRights } from "../lib/account";
import { useDay } from "../lib/day-turn";
import { isRequestFailure } from "../lib/query-client";
import { body, pageTitle } from "../ui/variants";
import { InTopBar } from "../ui/in-top-bar";
import { useDesktop } from "../lib/desktop";
import { Reading, SurfaceError } from "../ui/state-surfaces";

/** The status of a read made with no session, or with one that has ended. */
const SIGNED_OUT = 401;

// THE TABLE IS `app/navigation.ts`'s, and this file no longer keeps one.
// What the host needs from a row is exactly
// what the row already carries.

/**
 * The page's name, as a heading no one sees and every screen reader reads.
 *
 * WHY IT EXISTS. A page whose sections are all level two has an outline that starts in the
 * middle, and a screen reader navigating by heading finds no top.
 *
 * WHY A PHONE HIDES IT. It shows no page title — the tab bar says where one is.
 * `.visually-hidden` keeps the element out of the layout and IN the
 * accessibility tree. A desktop shows it, in the top bar (choice 1A).
 *
 * WHERE THE TEXT COMES FROM, and it moved in one step. It used to be read off
 * the engine's own page table, because copying it into `fr.json` while the tab
 * bar was still drawn from that table would have created a second source that
 * drifts silently until someone renames a tab. The table left the engine and
 * the string went with it: the row carries a KEY, `fr.json` carries the word,
 * and the tab bar reads the same key. D5's « dies by subtraction », applied to
 * a string.
 */
function PageHeading({ page }: { page: string }): ReactElement | null {
  const { t } = useTranslation();
  const desktop = useDesktop();
  const row = rowFor(page);
  if (!row) return null;
  return (
    <InTopBar slot="title">
      <h1 className={desktop ? pageTitle() : "visually-hidden"} data-part="page/heading">{t(row.labelKey)}</h1>
    </InTopBar>
  );
}

export function PageHost(): ReactElement | null {
  const state = useUiState();
  const page = state.page as string | undefined;
  const phase = state.phase as string | undefined;
  const migrated = rowFor(page);
  const rights = useRights();
  const everReady = useRemoteEverReady();
  const account = useAccount();
  useDay();
  const { t } = useTranslation();

  // `aria-busy` ON THE MAIN REGION, from the ONE place that knows every page's
  // phase. Marked on each page instead, it would be eight call sites and the
  // eighth would be forgotten — this repository has paid for that shape more
  // than once. A screen reader that is told a region is busy stops reading its
  // half-built contents and waits.
  useLayoutEffect(() => {
    const main = document.getElementById("port");
    if (!main) return;
    if (migrated && phase === "loading") main.setAttribute("aria-busy", "true");
    else main.removeAttribute("aria-busy");
  }, [migrated, phase]);

  if (!migrated) return null;
  const view = document.getElementById("view");
  if (!view) return null;
  // A PAGE ASKING FOR A RIGHT WAITS FOR THE ACCOUNT, so nothing it offers is
  // drawn to an account that will turn out not to hold it. Held, it draws; not
  // held, its address answers as one nobody serves (product-intent § 17): the
  // hidden heading too. The rights are observed, so one given while the page
  // stands draws it.
  // MEANWHILE THE PAGE SAYS SO: on a slow network it was blank under its header, with nothing to tell a page that
  // comes from one that never will. And an account that could not be read says why, with « Réessayer ». A session
  // that is over (401) is the sign-in's to say, over the whole page.
  // A PAGE THAT MAY OPEN ON WHAT THE SERVER HOLDS waits for that answer too.
  if (migrated.opens && (!rights.known || (everReady === undefined && migrated.opensAlso && !opensFor(migrated, rights)))) {
    if (account.isError && isRequestFailure(account.error) && account.error.status === SIGNED_OUT) return null;
    return createPortal(
      <div className={body({ bounded: migrated.root === "body" })} data-part="page/opening" aria-busy={account.isError ? undefined : "true"}>
        {account.isError ? (
          <SurfaceError subject={t("navigation.accountSubject")} failure={account.error}
            onRetry={() => void account.refetch()} />
        ) : <Reading count={4} />}
      </div>,
      view,
    );
  }
  const held = opensFor(migrated, rights);
  const { root } = held ? migrated : NOT_FOUND_ROW;
  const Body = held ? migrated.Body : NotFoundPage;
  return createPortal(
    <>
      <PageHeading page={held ? page as string : NOT_FOUND_ROW.id} />
      {root ? (
        <div
          // THE ROOT IS A NAME, AND THE VARIANT IS ITS STYLE. Five pages declare
          // `root: "body"` in the table above, so this one element carries the
          // page column for most of the application — and it was the site the
          // first pass of phase 6 missed, because the class arrives as a VALUE
          // from a table rather than as a literal in the markup.
          // ONE THAT STANDS AN INDEX BESIDE ITS SECTION bounds each of the two itself.
          className={root === "body" ? body({ bounded: !(held && migrated.split) }) : root}
        >
          <CeilingNotice />
          <Body />
        </div>
      ) : (
        <>
          <CeilingNotice />
          <Body />
        </>
      )}
    </>,
    view,
  );
}
