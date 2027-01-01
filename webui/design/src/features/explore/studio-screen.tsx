// A studio's page, and a network's: the same list, never one name for both. A large catalogue is read page by page.
import type { ReactElement } from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { useRights } from "../../lib/account";
import { dateLabel, today } from "../../lib/clock";
import type { Schemas } from "../../lib/contract-schemas";
import { SurfaceError } from "../../ui/state-surfaces";
import { actionButton, filterPill, formControl } from "../../ui/variants";
import type { FollowPorts } from "./follow-acts";
import { followedKeys } from "./follow-keys";
import { useAllPages } from "./pages";
import { ExploreFrame, Filters, Head, KindTabs, Meter, Note } from "./parts";
import { studioQuery, studioTitlesQuery, type Section, type StudioOf } from "./queries";
import { RuleButton } from "./rule-button";
import { useSelection } from "./selection";
import { kept, tallied } from "./shape";
import { Ahead, NothingThere, ReadingPosters, SelectionHead, TitleGallery, type Marking } from "./title-list";
import type { Kind } from "./types";
import { changed, type ExploreView } from "./view";

/** The oldest year the year's pill offers. */
const OLDEST = 1920;

/** What a studio's page is given by its route. */
export type StudioProps = {
  id: string;
  of: StudioOf;
  view: ExploreView;
  onView: (view: ExploreView) => void;
  follows: readonly Schemas["Follow"][] | undefined;
  ports: FollowPorts;
};

/**
 * A studio's or a network's page.
 *
 * @param props See `StudioProps`.
 * @returns The screen.
 */
export function StudioScreen({ id, of, view, onView, follows, ports }: StudioProps): ReactElement {
  const { t } = useTranslation();
  const rights = useRights();
  const canAsk = rights.holds("acquisition.request");
  const followed = followedKeys(follows, rights);
  const studio = useQuery(studioQuery(id, of));
  // A NETWORK AIRS SHOWS ALONE.
  const kind: Kind = of === "network" ? "show" : view.tab ?? (studio.data?.movies === 0 ? "show" : "movie");
  const asked = (section: Section) => studioTitlesQuery({ id, of, kind, section, all: view.all === true, year: view.year ?? null });
  const released = useInfiniteQuery({ ...asked("released"), enabled: studio.data !== undefined });
  const upcoming = useAllPages(asked("upcoming"), canAsk && studio.data !== undefined);
  const undated = useAllPages(asked("undated"), canAsk && studio.data !== undefined);
  const itemsOf = (answer: typeof released) => answer.data?.pages.flatMap((page) => page.items) ?? [];
  const served = itemsOf(released);
  const all = canAsk ? served : kept(served, "held", followed);
  const drawn = kept(all, view.only ?? "all", followed);
  const ahead = canAsk ? [...itemsOf(upcoming), ...itemsOf(undated)] : [];
  const total = (answer: typeof released) => answer.data?.pages[0]?.total ?? 0;
  const first = released.data?.pages[0];
  const selection = useSelection(drawn, followed, ports);
  const marking: Marking = { followed, canAsk, ports };
  const set = (change: Partial<ExploreView>) => onView(changed(view, change));

  if (studio.isError) {
    return (
      <ExploreFrame screenKey="studio" head={null}>
        <SurfaceError subject={t(`screens.explore.${of}Subject`)} failure={studio.error} onRetry={() => void studio.refetch()} />
      </ExploreFrame>
    );
  }
  const data = studio.data;
  if (data === undefined) return <ExploreFrame screenKey="studio" head={null}><ReadingPosters /></ExploreFrame>;
  const line = [t(`screens.explore.${of}`), data.country, data.parent?.name].filter(Boolean).join(" · ");
  const keptFrom = data.keptFrom ?? first?.keptFrom;
  const years = Array.from({ length: Number(today().slice(0, 4)) - OLDEST + 1 }, (_, index) => Number(today().slice(0, 4)) - index);
  return (
    <ExploreFrame screenKey="studio" selecting={selection.selecting} head={(
      <>
        <Head name={data.name} line={line} picture={data.logo} shape="studio" />
        {canAsk && data.totals ? <Meter tally={tallied(data.totals, all, followed)} /> : null}
        {of === "studio" && rights.holds("acquisition.follow") ? (
          <RuleButton on={{ criterion: "studio", value: String(data.id), name: data.name }} label={t("screens.explore.followStudio")} />
        ) : null}
      </>
    )}>
      {of === "studio" ? (
        <KindTabs kind={kind} movies={data.movies} shows={data.shows} onKind={(next) => { selection.end(); set({ tab: next }); }} />
      ) : null}
      {canAsk ? (
        <Filters only={view.only ?? "all"} onOnly={(only) => set({ only })}>
          <select className={`${formControl()} w-auto`} aria-label={t("screens.explore.year")} data-part="explore/year"
            value={view.year ?? ""} onChange={(event) => set({ year: Number(event.currentTarget.value) || undefined })}>
            <option value="">{t("screens.explore.allYears")}</option>
            {years.map((year) => <option key={year} value={year}>{year}</option>)}
          </select>
          <button type="button" className={`${filterPill()} min-h-[36px]`} aria-pressed={view.all === true} data-part="explore/all"
            onClick={() => set({ all: !view.all })}>
            {t("screens.explore.seeAll")}
          </button>
        </Filters>
      ) : null}
      {keptFrom ? <Note part="explore/kept">{t("screens.explore.kept", { date: dateLabel(keptFrom) ?? keptFrom })}</Note> : null}
      {first?.possessionUnknown ? <Note part="explore/unknown">{t("screens.explore.possessionUnknown")}</Note> : null}
      {first?.complete === false && view.only === "held" ? (
        <Note part="explore/incomplete">{t("screens.explore.incomplete")}</Note>
      ) : null}
      <Ahead titles={ahead} total={total(upcoming) + total(undated)} open={view.ahead === true}
        onToggle={() => set({ ahead: !view.ahead })} marking={marking} />
      {released.isError ? (
        <SurfaceError subject={t("screens.explore.listSubject")} failure={released.error} onRetry={() => void released.refetch()} />
      ) : first === undefined ? <ReadingPosters />
        : drawn.length === 0 && !released.hasNextPage ? (
          <NothingThere lead={t(all.length === 0 ? `screens.explore.none.${kind}` : "screens.explore.filtered")}
            said={all.length === 0 ? t("screens.explore.noneSaid") : ""} />
        ) : (
          <>
            <SelectionHead said={t("screens.explore.shown", { shown: drawn.length, total: first.total })}
              marking={marking} selection={selection} />
            <TitleGallery titles={drawn} marking={marking} selection={selection} role={false}
              question={`studio:${of}:${id}:${kind}:${view.only ?? "all"}:${view.year ?? ""}:${view.all ?? ""}`} />
            {released.hasNextPage ? (
              <button type="button" className={`${actionButton({ kind: "cardFoot", size: "footer" })} min-h-[44px]`} data-part="explore/more"
                disabled={released.isFetchingNextPage} onClick={() => void released.fetchNextPage()}>
                {t("screens.explore.more")}
              </button>
            ) : null}
          </>
        )}
    </ExploreFrame>
  );
}
