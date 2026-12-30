// design/src/app/not-found.tsx
// An address that leads nowhere, answered honestly: what was asked for is
// NAMED, nothing is claimed to be broken, and two ways out are offered — the
// page one would have gone to anyway, and the menu that lists every page.
//
// The address is printed exactly as it was typed. Rewriting it to something
// that exists would quietly turn a mistyped link into a different one.
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { useUiState } from "../lib/store-access";
import { useRights } from "../lib/account";
import { NOT_FOUND_ROW, entryPageFor, rowFor } from "./navigation";
import { escapeHtml } from "../lib/markup-text";
import { actionButton, crossReference, crossReferenceLink, emptyNote } from "../ui/variants";
import { Markup, emptyNoteMarkup } from "../ui/markup";

/**
 * The address in the bar, as the person typed it.
 *
 * @returns The path, or nothing where no document carries one.
 */
function currentAddress(): string {
  return typeof location === "undefined" ? "" : location.pathname;
}

export function NotFoundPage(): ReactElement {
  const state = useUiState();
  const { t } = useTranslation();
  const rights = useRights();
  // A PAGE OR A SCREEN THE ACCOUNT DOES NOT OPEN IS DRAWN HERE WITH NO ADDRESS RECORDED: the address asked is then the
  // one in the bar, never the placeholder nor the one an earlier dead link recorded.
  const recorded = state.page === NOT_FOUND_ROW.id ? (state.notFound as string) : "";
  const asked = recorded || currentAddress() || t("screens.notFound.bodyFallback");
  // THE WAY OUT IS A PAGE THIS ACCOUNT OPENS: the button led to Acquisition, the very page refused.
  const entry = rowFor(entryPageFor(rights));
  return (
    <>
      <Markup
        className={emptyNote()} data-part="empty-state"
        html={emptyNoteMarkup(
            t("screens.notFound.title"),
            `${t("screens.notFound.bodyBefore")}<code>${escapeHtml(asked)}</code>${t("screens.notFound.bodyAfter")}`,
          )}
      />
      {entry === undefined || !rights.known ? null : (
        <button className={actionButton({ kind: "cardFoot", tone: "solid" })} data-part="card/foot" data-solid="" data-go={entry.id}>
          {t("screens.notFound.toPage", { page: t(entry.labelKey) })}
        </button>
      )}
      <button className={crossReference()} data-part="cross-reference" data-drawer="1">
        {t("screens.notFound.allPages")}
        <span className={crossReferenceLink()}>{t("screens.notFound.menuLink")}</span>
      </button>
    </>
  );
}
