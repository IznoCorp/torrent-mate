// « Historique »: the viewings by day, filtered by the pills and the search over them.
import { useEffect, useRef, type ReactElement } from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useUiState, writeUiState } from "../../lib/store-access";
import { PageMissed } from "../../ui/page-missed";
import { PillSelect } from "../../ui/pill-select";
import { SearchField } from "../../ui/search-field";
import { SplitView } from "../../ui/split-view";
import { Reading, SurfaceError } from "../../ui/state-surfaces";
import { actionButton, emptyNote, filterZone, pillBar, pillScroll } from "../../ui/variants";
import { ViewingDetail } from "./detail";
import { grouped, instantOf, type Row } from "./grouping";
import { choicesQuery, filtersOf, viewingsQuery, type Choices, type Filters } from "./queries";
import { ViewingRow } from "./rows";
import { dayHeading, rows as rowList } from "./variants";
import { dayHeadingOf, nameOf } from "./words";

/** The search and the four pills. A pill with nothing to choose between is not drawn: one's own history has no account to pick. */
function HistoryFilters({ filters, choices }: { filters: Filters; choices: Choices | undefined }): ReactElement {
  const { t } = useTranslation();
  const person = choices?.people.find((one) => String(one.id) === filters.person);
  const device = choices?.devices.find((one) => String(one.id) === filters.device);
  return (
    <div className={filterZone({ place: "body" })} data-part="playback/filters">
      <SearchField id="playback-search" value={filters.q} label={t("screens.playback.search")} placeholder={t("screens.playback.search")}
        clearLabel={t("screens.acquisition.clearLabel")} clear={{ "data-clear-filter": "playQuery" }}
        onSearch={(words) => writeUiState({ playQuery: words })} />
      <div className={pillBar()}>
        <div className={pillScroll()} data-part="pill/list">
          {(choices?.people.length ?? 0) > 1 || filters.person ? (
            <PillSelect label={person ? nameOf(person) : t("screens.playback.allPeople")} pressed={filters.person !== ""}
              attributes={{ "data-playback-filter": "person" }} />
          ) : null}
          <PillSelect label={t(`screens.playback.period.${filters.period || "all"}`)} pressed={filters.period !== ""}
            attributes={{ "data-playback-filter": "period" }} />
          <PillSelect label={t(`screens.playback.kind.${filters.kind || "all"}`)} pressed={filters.kind !== ""}
            attributes={{ "data-playback-filter": "kind" }} />
          {(choices?.devices.length ?? 0) > 1 || filters.device ? (
            <PillSelect label={device?.name ?? t("screens.playback.allDevices")} pressed={filters.device !== ""}
              attributes={{ "data-playback-filter": "device" }} />
          ) : null}
        </div>
      </div>
    </div>
  );
}

/** The rows under their days. */
function byDay(rows: Row[]): { day: string; rows: Row[] }[] {
  const days: { day: string; rows: Row[] }[] = [];
  for (const row of rows) {
    const day = dayHeadingOf(instantOf(row.viewings[row.viewings.length - 1]));
    if (days.at(-1)?.day === day) days[days.length - 1].rows.push(row);
    else days.push({ day, rows: [row] });
  }
  return days;
}

/** The way to the next page, taken by itself as it comes into view. */
function More({ next, busy }: { next: () => void; busy: boolean }): ReactElement {
  const { t } = useTranslation();
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (busy || !button.current || typeof IntersectionObserver === "undefined") return;
    const watch = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) next();
    }, { rootMargin: "200px" });
    watch.observe(button.current);
    return () => watch.disconnect();
  }, [next, busy]);
  return (
    <button ref={button} className={actionButton({ kind: "panelAction" })} data-part="playback/more" onClick={next} aria-busy={busy || undefined}>
      {t("screens.playback.more")}
    </button>
  );
}

/** The tab. */
export function HistoryTab(): ReactElement {
  const { t } = useTranslation();
  const state = useUiState();
  const filters = filtersOf(state);
  const choices = useQuery(choicesQuery);
  const read = useInfiniteQuery(viewingsQuery(filters));
  const total = read.data?.pages[0]?.total;
  const viewings = read.data?.pages.flatMap((page) => page.viewings) ?? [];
  const filtered = Object.values(filters).some((value) => value !== "");
  const days = byDay(grouped(viewings));
  // WHAT THE DETAIL SHOWS: the row chosen. The first is chosen for the reader, and kept: a viewing written above it
  // changes nothing of what they are reading.
  const shown = viewings.find((one) => one.id === state.playViewing);
  const first = days[0]?.rows[0]?.viewings[0];
  return (
    <div className="flex flex-col gap-4">
      <HistoryFilters filters={filters} choices={choices.data} />
      {read.isError && !read.data ? (
        <SurfaceError subject={t("screens.playback.historySubject")} failure={read.error} onRetry={() => void read.refetch()} />
      ) : total === undefined ? <Reading count={4} /> : (
        <SplitView
          chooseDefault={() => { if (first) writeUiState({ playViewing: first.id }); }}
          list={(beside) => (
            <div className={rowList()}>
              <p className="m-0 text-2 text-muted-foreground" data-part="playback/count">{t("screens.playback.count", { count: total })}</p>
              {total === 0 ? (
                <div className={emptyNote()} data-part="playback/empty">
                  <b>{t(`screens.playback.${filtered ? "noneMatch" : "none"}`)}</b>
                </div>
              ) : null}
              {days.map(({ day, rows }) => (
                <section key={day} className="flex flex-col gap-4" data-part="playback/day">
                  <h2 className={dayHeading()}>{day}</h2>
                  {rows.map((row) => (
                    <ViewingRow key={row.viewings[row.viewings.length - 1].id} row={row}
                      selected={beside && row.viewings.some((one) => one.id === shown?.id)} />
                  ))}
                </section>
              ))}
              {/* A PAGE THAT FAILED IS ASKED AGAIN BY THE READER, or by the return of the network
                  (`lib/read-recovery.ts`): the foot that takes it by itself would ask without end. */}
              {!read.hasNextPage ? null : read.isError ? (
                <PageMissed retry={t("screens.maintenance.retry")} onRetry={() => void read.fetchNextPage()}>
                  <b>{t("screens.maintenance.loadErrorLead")}</b>
                  {t("screens.maintenance.loadErrorRest", { count: viewings.length })}
                </PageMissed>
              ) : <More next={() => void read.fetchNextPage()} busy={read.isFetchingNextPage} />}
            </div>
          )}
          detail={(beside) => beside && shown ? <ViewingDetail key={shown.id} viewing={shown} /> : null}
        />
      )}
    </div>
  );
}
