// The journal's rows, a page at a time: the next one is asked when its foot
// comes into view, as the library's list asks (`features/library/library-list.tsx`).
import { useEffect, useRef, useState, type ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { Disclosure } from "../../ui/disclosure";
import { FactRows } from "../../ui/fact-rows";
import {
  actionButton, factDetail, factList, factName, factRow, factRowBody, factValue, loadError, loadErrorAction, loadFooter,
  section, skeleton,
} from "../../ui/variants";
import { journalLines, type JournalLine } from "./compose";
import { askNextPage, journalShifted, rereadIfShifted, type useDeletionJournal } from "./queries";

/** How many files of an act are drawn before the rest is asked for. */
const DRAWN = 50;

/**
 * What one act did to a medium's files, told once, each file folded under it.
 *
 * @param properties The line, and what it did to each file.
 * @returns The row.
 */
function ActRow({ line, each }: { line: JournalLine; each: string[] }): ReactElement {
  const { t } = useTranslation();
  const [drawn, setDrawn] = useState(DRAWN);
  return (
    <li className={factRow()} data-part="journal/act">
      <div className={factRowBody()}>
        <span className={factName({ wraps: true })}>{line.label}</span>
        <span className={factValue()}>{line.value}</span>
        <span className={factDetail()}>{line.secondaryLine}</span>
        <div className={factDetail()}>
          <Disclosure data-part="journal/each" summary={t("screens.maintenance.act.open")}>
            <ol className="flex flex-col gap-3 m-0 p-0 pb-4 list-none">
              {each.slice(0, drawn).map((sentence, index) => <li key={index}>{sentence}</li>)}
            </ol>
            {each.length > drawn ? (
              <button type="button" className={actionButton({ kind: "panelAction", tone: "plain" })} onClick={() => setDrawn(drawn + DRAWN)}>
                {t("screens.maintenance.act.rest", { count: Math.min(DRAWN, each.length - drawn) })}
              </button>
            ) : null}
          </Disclosure>
        </div>
      </div>
    </li>
  );
}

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
      <ol className={factList()} data-part="flux">
        {journalLines(rows, journal.hasNextPage).map((line) => (line.each === undefined
          ? <FactRows key={line.id} rows={[line]} /> : <ActRow key={line.id} line={line} each={line.each} />))}
      </ol>
      <div className={loadFooter()} ref={footRef}>
        {foot}
      </div>
    </>
  );
}
