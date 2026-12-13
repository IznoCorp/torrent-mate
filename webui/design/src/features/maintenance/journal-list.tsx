// The journal's rows, a page at a time: the next one is asked when its foot
// comes into view, as the library's list asks (`features/library/library-list.tsx`).
import { useEffect, useRef, type ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { FactRows } from "../../ui/fact-rows";
import { factList, loadError, loadErrorAction, loadFooter, section, skeleton } from "../../ui/variants";
import { journalRow } from "./compose";
import { askNextPage, journalShifted, rereadIfShifted, type useDeletionJournal } from "./queries";

/**
 * The journal's note, its rows held so far, and what stands under them.
 *
 * @param properties The journal's query.
 * @returns The note, the list and its foot.
 */
export function JournalList({ journal }: { journal: ReturnType<typeof useDeletionJournal> }): ReactElement {
  const { t } = useTranslation();
  const footRef = useRef<HTMLDivElement>(null);
  const pages = journal.data?.pages ?? [];
  const rows = pages.flatMap((page) => page.rows);
  // THE NEWEST PAGE'S TOTAL: the journal grows while it is being read.
  const total = pages.at(-1)?.total ?? 0;

  useEffect(() => rereadIfShifted(journal));

  useEffect(() => {
    const foot = footRef.current;
    // The port this foot is in, never the first one of the document.
    const port = foot?.closest(".port") ?? null;
    // Nor over shifted pages: they are read again first.
    if (!foot || !port || !journal.hasNextPage || journal.isFetching || journal.isError || journalShifted(pages)) {
      return undefined;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) askNextPage(journal);
      },
      { root: port, rootMargin: "220px" },
    );
    observer.observe(foot);
    return () => observer.disconnect();
  });

  let foot: ReactElement | null = null;
  if (journal.hasNextPage && journal.isError) {
    foot = (
      <div className={loadError()} data-part="load-error">
        <b>{t("screens.maintenance.loadErrorLead")}</b>
        {t("screens.maintenance.loadErrorRest", { count: rows.length })}
        <button className={loadErrorAction()} onClick={() => askNextPage(journal)}>
          {t("screens.maintenance.retry")}
        </button>
      </div>
    );
  } else if (journal.hasNextPage) {
    foot = (
      <div className={section()} data-part="section">
        <div className={skeleton({ shape: "row" })} data-skeleton="" />
      </div>
    );
  }

  return (
    <>
      <div className="note" data-part="note">
        {t("screens.maintenance.journalNote", { total })}
      </div>
      <ol className={factList()} data-part="flux">
        <FactRows rows={rows.map(journalRow)} />
      </ol>
      <div className={loadFooter()} ref={footRef}>
        {foot}
      </div>
    </>
  );
}
