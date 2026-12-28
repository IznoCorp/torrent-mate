// design/src/features/library/page.tsx
// The fifth migrated PAGE, and the first whose CONTENT the fragment used to
// write after the page was drawn: legacy `viewLibrary()` returned a skeleton —
// an empty `#libitems`, an empty `#libcount` — and `fillLib()` / `libFoot()` /
// `paintLibCount()` filled it as the operator scrolled, `fillLib` replacing the
// element outright (`box.outerHTML = …`). Two worlds writing one container is
// what tore the React root down once already, so the list and its loading move
// here WITH the page rather than leaving a seam behind.
//
// Markup is TRANSPLANTED, not translated. The rows are `library-rows.ts`'s
// markup over `ui/tile.ts` and `ui/rows.ts`: they carry the `data-*` the
// tap registry and the delegation read (`data-tile`, `data-del`,
// `data-selected-title`, `data-panel`, `data-mediasheet`), attribute for attribute.
//
// THE SELECTION BAR MOVED, and this comment said the opposite for a lot and a
// half (B-392). React draws it: `features/library/selection-bar.tsx`, with
// `data-part="selection/bar"`, its own region role and its own translated
// label, and it decides on its own whether it is drawn at all:
// `content.state.page === "lib"`, inside that component, which is the very
// ownership the old sentence denied (B-395 — the bar used to sit over
// Acquisition). A tile's toggle is a store write the bar reads; nothing paints
// it by hand.
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { useUiState } from "../../lib/store-access";
import { useLibraryCategories, useLibraryIncomplete } from "./queries";
import { incompleteListed } from "./category-filter";
import { useRights } from "../../lib/account";
import { IncompleteLens } from "./incomplete-lens";
import { CountLine, SelectAction } from "./library-count";
import { incompleteCount, LibraryHead } from "./library-head";
import { LibraryList } from "./library-list";
import { SameIdFolders } from "./same-id-folders";
import { QueuedActs } from "../../ui/queued-acts";
import { body, countLine, sectionCount, statusDot } from "../../ui/variants";

/** The acts this page asks, which it shows while they wait and says the end of. */
const LIBRARY_ACTS = ["delete_library", "keep_folder"] as const;

export function LibraryPage(): ReactElement | null {
  const state = useUiState();
  const { t } = useTranslation();
  const incomplete = useLibraryIncomplete();
  const INCOMPLETE = incomplete.data;
  // THE SAME REMEMBERED PILL THE LENS AND ITS HEAD READ: the count line counts what they keep.
  const { data: CATS = [] } = useLibraryCategories();
  const category = CATS.find((entry) => entry.id === state.libCat);
  const rights = useRights();
  // THE « INCOMPLETS » LENS'S RESOURCE IS READ HERE, for every lens, exactly
  // where it was read before this page was cut: the read starts when the page
  // mounts, so the lens paints full on its first frame instead of over an empty
  // body. The « récent » lens does NOT read its own: it draws the same `LibraryList`, which is the
  // listing in the source's own order — a second read of the same rows would
  // be a second answer to one question (§13), and `RECENT` is the fixture that
  // arrangement made redundant.

  if (state.libLens === "inc") {
    return (
      <>
        <LibraryHead />
        <QueuedActs verbs={LIBRARY_ACTS} standsAlone />
        <div className={countLine()} data-part="count-line" data-region="library/count-line">
          <span className={statusDot({ tone: "warning" })} data-part="status-dot"></span>
          <span>{t("screens.library.incompleteTitle")}</span>
          {/* NO FIGURE BEFORE THE LIST IS READ: a zero there says that no series lacks an episode. */}
          {INCOMPLETE === undefined ? null : (
            <span className={sectionCount()} data-part="count-line/count">
              {incompleteListed(INCOMPLETE, category, String(state.q ?? ""), incompleteCount(INCOMPLETE.length))}
            </span>
          )}
        </div>
        <IncompleteLens
          rows={INCOMPLETE}
          failed={incomplete.isError}
          failure={incomplete.error}
          onRetry={() => void incomplete.refetch()}
        />
      </>
    );
  }

  if (state.libLens === "rec") {
    return (
      <>
        <LibraryHead />
        <QueuedActs verbs={LIBRARY_ACTS} standsAlone />
        <div className={countLine()} data-part="count-line" data-region="library/count-line">
          <span>{t("screens.library.recentTitle")}</span>
        </div>
        <div className={body()} data-part="surface/body" data-region="library/body">
          <div className="note" data-part="note">
            <b>{t("screens.library.recentNoteLead")}</b>
            {t("screens.library.recentNoteMiddle")}
            <em>{t("screens.library.recentNoteEmphasis")}</em>
            {t("screens.library.recentNoteEnd")}
          </div>
          <LibraryList />
        </div>
      </>
    );
  }

  return (
    <>
      <LibraryHead />
        <QueuedActs verbs={LIBRARY_ACTS} standsAlone />
      <div className={countLine()} data-part="count-line" data-region="library/count-line">
        <CountLine />
        {/* SELECTING IS FOR DELETING: absent without `library.delete` (§ 17), and over no title. */}
        {rights.holds("library.delete") ? <SelectAction /> : null}
      </div>
      <div className={body()} data-part="surface/body" data-region="library/body">
        <div className="note" data-part="note">
          <b>{t("screens.library.mediaNoteLead")}</b>
          {t("screens.library.mediaNoteMiddle")}
          <code>{t("screens.library.mediaNoteRoute")}</code>
          {t("screens.library.mediaNoteEnd")}
        </div>
        {/* SETTLED BY WHO MAY DELETE: the read is not asked without the right (§ 17). */}
        {rights.holds("library.delete") ? <SameIdFolders /> : null}
        <LibraryList />
        <div className="note" data-part="note">
          <b>{t("screens.library.loadingNoteLead")}</b>
          {t("screens.library.loadingNoteMiddle")}
          <code>{t("screens.library.loadingNoteDatabase")}</code>
          {t("screens.library.loadingNoteEnd")}
        </div>
      </div>
    </>
  );
}

