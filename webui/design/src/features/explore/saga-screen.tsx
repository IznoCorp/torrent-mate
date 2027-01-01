// A saga's page: the films of a collection, newest first, read as the follow rules read it.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { useRights } from "../../lib/account";
import { today } from "../../lib/clock";
import type { Schemas } from "../../lib/contract-schemas";
import { SurfaceError } from "../../ui/state-surfaces";
import { followedKeys } from "./follow-keys";
import { ExploreZone } from "./list-zone";
import { AheadRow, ExploreFrame, Head, Meter, Note } from "./parts";
import { sagaQuery } from "./queries";
import { tallied, viewed } from "./shape";
import { NothingThere, ReadingPosters, TitleList } from "./title-list";
import type { ExploreTitle } from "./types";
import { changed, type ExploreView } from "./view";

/**
 * A collection's titles as every list draws them: a requested one is followed, a refused one still asked for.
 *
 * @param matches The rule's preview.
 * @param day Today, as `YYYY-MM-DD`.
 * @returns The released ones, newest first, and those to come, nearest first, the undated last.
 */
export function sagaTitles(matches: readonly Schemas["RuleMatch"][], day: string): {
  released: ExploreTitle[];
  ahead: ExploreTitle[];
} {
  const titles = matches.flatMap((match): ExploreTitle[] => {
    const tmdbId = (match.ids as { tmdb?: number } | null)?.tmdb;
    if (tmdbId === undefined) return [];
    const upcoming = match.releaseDate === null || match.releaseDate > day;
    return [{
      kind: match.kind === "show" ? "show" : "movie", tmdbId, ids: match.ids as ExploreTitle["ids"], title: match.title,
      year: match.year, releaseDate: match.releaseDate, poster: match.poster, roles: [], group: "main", upcoming,
      state: match.state === "held" ? "held" : match.state === "requested" ? "followed" : "none",
      followed: match.state === "requested", refused: match.state === "refused",
      ...(match.estimatedBytes === null ? {} : { estimatedBytes: match.estimatedBytes }),
    }];
  });
  const when = (title: ExploreTitle) => title.releaseDate ?? "9999";
  return {
    released: titles.filter((title) => !title.upcoming).sort((one, other) => when(other).localeCompare(when(one))),
    ahead: titles.filter((title) => title.upcoming).sort((one, other) => when(one).localeCompare(when(other))),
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
  const saga = useQuery(sagaQuery(id));
  const { released, ahead } = sagaTitles(saga.data?.matches ?? [], today());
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
