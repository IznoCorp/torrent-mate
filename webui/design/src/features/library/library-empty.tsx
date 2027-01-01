import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { useLibraryCategories } from "./queries";
import { useUiState } from "../../lib/store-access";
import { actionButton, emptyNote } from "../../ui/variants";
import { useRights } from "../../lib/account";
import { screens } from "../../lib/shell-doors";
import { readsTheMocksSample } from "../../lib/mock-sample";
import { isWholeLibrary } from "./category-filter";

// The note stands in the list's own container: across all of it, never in the
// first column of the gallery.
const NOTE = `${emptyNote()} col-span-full`;

// What the list says when it has nothing to show, and the two reasons are not
// the same sentence: a search that matched nothing is not a category this
// prototype does not carry.
export function EmptyLibrary(): ReactElement {
  const state = useUiState();
  const { t } = useTranslation();
  const { data: CATS = [] } = useLibraryCategories();
  // OFFERED TO WHO MAY ASK FOR A MEDIUM, as the « ＋ » is (F65).
  const mayAsk = useRights().holds("acquisition.request");
  const category = CATS.find((entry) => entry.id === state.libCat);
  // THE CATEGORY AS ITS PILL WRITES IT, quoted: lower-cased after « dans » it read « dans animation ».
  const filter = category && category.includes ? t("screens.library.categoryNamed", { label: category.label }) : null;
  if ((state.q as string).trim() !== "") {
    return (
      <div className={NOTE} data-part="empty-state">
        <b>
          {t("screens.library.emptySearchLead", { query: state.q as string })}
          {filter
            ? t("screens.library.emptySearchInCategory", { category: filter })
            : ""}
          {t("screens.library.emptySearchDot")}
        </b>
        {t("screens.library.emptySearchBody")}
        {filter ? (
          t("screens.library.emptySearchNarrow")
        ) : mayAsk ? (
          <>
            <br />
            <br />
            {t("screens.library.emptySearchElsewhereLead")}
            {/* IT OPENS THE « + » SCREEN ON THE TEXT SEARCHED: drawn in bold, « ajoutez-le » looked like a link and
                answered no tap. */}
            <button
              type="button"
              className={`${actionButton({ kind: "panelAction" })} mt-5`}
              data-part="empty-state/add"
              onClick={() => screens.add((state.q as string).trim(), "follow")}
            >
              {t("screens.library.emptySearchElsewhereAction")}
            </button>
          </>
        ) : null}
      </div>
    );
  }
  // NOTHING SEARCHED AND NO CATEGORY CHOSEN: the library holds nothing, and no view is hiding it.
  if (isWholeLibrary(state)) {
    return (
      <div className={NOTE} data-part="empty-state">
        <b>{t("screens.library.emptyWholeLead")}</b>
        {t("screens.library.emptyWholeBody")}
        {mayAsk ? (
          <>
            <br />
            <button
              type="button"
              className={`${actionButton({ kind: "panelAction" })} mt-5`}
              data-part="empty-state/add"
              onClick={() => screens.add("", "follow")}
            >
              {t("screens.library.emptyWholeAction")}
            </button>
          </>
        ) : null}
      </div>
    );
  }
  return (
    <div className={NOTE} data-part="empty-state">
      <b>
        {t("screens.library.emptyCategoryLead", {
          category: filter ?? t("screens.library.emptyCategoryFallback"),
        })}
      </b>
      {readsTheMocksSample() ? (
        <>
          {t("screens.library.emptyCategoryMiddle")}
          <b>{category?.count ?? 0}</b>
          {t("screens.library.emptyCategoryEnd")}
        </>
      ) : null}
    </div>
  );
}
