// A saga's page: the films of a collection, newest first.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { useRights } from "../../lib/account";
import { dateLabel } from "../../lib/clock";
import type { Schemas } from "../../lib/contract-schemas";
import { SurfaceError } from "../../ui/state-surfaces";
import { followedKeys } from "./follow-keys";
import { ExploreZone } from "./list-zone";
import { AheadRow, ExploreFrame, Head, Meter, Note } from "./parts";
import { sagaTitlesQuery } from "./queries";
import { tallied, viewed } from "./shape";
import { NothingThere, ReadingPosters, TitleList } from "./title-list";
import type { ExploreTitle } from "./types";
import { changed, type ExploreView } from "./view";

/**
 * A saga's films in the page's two lists.
 *
 * @param films The films served.
 * @returns The released ones, newest first, and those to come, nearest first, the undated last.
 */
export function sagaLists(films: readonly ExploreTitle[]): { released: ExploreTitle[]; ahead: ExploreTitle[] } {
  const when = (title: ExploreTitle) => title.releaseDate ?? "9999";
  const isAhead = (title: ExploreTitle) => title.upcoming || title.releaseDate === null;
  return {
    released: films.filter((title) => !isAhead(title)).sort((one, other) => when(other).localeCompare(when(one))),
    ahead: films.filter(isAhead).sort((one, other) => when(one).localeCompare(when(other))),
  };
}

/** What a saga's page is given by its route. */
export type SagaProps = {
  id: string;
  name: string;
  view: ExploreView;
  onView: (view: ExploreView) => void;
  /** Opens another list of the page over this one: « Retour » gives this one back. */
  onOpen: (view: ExploreView) => void;
  follows: readonly Schemas["Follow"][] | undefined;
};

/**
 * A saga's page. It proposes what the library lacks, so it is the asking accounts' alone.
 *
 * @param props See `SagaProps`.
 * @returns The screen.
 */
export function SagaScreen({ id, name, view, onView, onOpen, follows }: SagaProps): ReactElement {
  const { t } = useTranslation();
  const rights = useRights();
  const canAsk = rights.holds("acquisition.request");
  const followed = followedKeys(follows, rights);
  const saga = useQuery(sagaTitlesQuery(id));
  const { released, ahead } = sagaLists(saga.data?.items ?? []);
  const isAhead = view.part === "upcoming";
  const listed = isAhead ? ahead : released;
  const keptBy = (one: ExploreView) => viewed(listed, one, followed);
  const drawn = keptBy(view);
  return (
    <ExploreFrame screenKey="saga" head={(
      <Head name={name} line={t(isAhead ? "screens.explore.aside.upcoming.label" : "screens.explore.saga")} picture={null} shape="studio">
        {saga.data && !saga.data.possessionUnknown ? (
          <Meter tally={tallied(listed, followed)} />
        ) : null}
      </Head>
    )}>
      <ExploreZone count={saga.data && drawn.length} page={{
        view, onView, kinds: ["movie"], whole: true, possession: true, ahead: isAhead,
        count: saga.data ? (one) => keptBy(one).length : undefined,
      }} />
      {saga.data?.possessionUnknown ? <Note part="explore/unknown">{t("screens.explore.possessionUnknown")}</Note> : null}
      {saga.data?.keptFrom ? (
        <Note part="explore/kept">{t("screens.explore.kept", { date: dateLabel(saga.data.keptFrom) ?? saga.data.keptFrom })}</Note>
      ) : null}
      {isAhead ? null : (
        <AheadRow count={ahead.length} nearest={ahead[0]} onOpen={() => onOpen(changed({}, { part: "upcoming", mode: view.mode }))} />
      )}
      {saga.isError ? (
        <SurfaceError subject={t("screens.explore.listSubject")} failure={saga.error} onRetry={() => void saga.refetch()} />
      ) : saga.data === undefined ? <ReadingPosters />
        : drawn.length === 0 ? <NothingThere nothing={listed.length === 0} searched={Boolean(view.q)} />
          : <TitleList titles={drawn} followed={followed} role={false} mode={view.mode}
            question={`saga:${id}:${JSON.stringify(view)}`} />}
    </ExploreFrame>
  );
}
