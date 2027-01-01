// A saga's page: the films of a collection, newest first, read as the follow rules read it.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { useRights } from "../../lib/account";
import { today } from "../../lib/clock";
import type { Schemas } from "../../lib/contract-schemas";
import { SurfaceError } from "../../ui/state-surfaces";
import { followedKeys } from "./follow-keys";
import { ExploreFrame, Filters, Head, Meter, Note, SortLine } from "./parts";
import { sagaQuery } from "./queries";
import { kept, markOf } from "./shape";
import { Ahead, NothingThere, ReadingPosters, TitleGallery } from "./title-list";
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
  follows: readonly Schemas["Follow"][] | undefined;
};

/**
 * A saga's page. It proposes what the library lacks, so it is the asking accounts' alone.
 *
 * @param props See `SagaProps`.
 * @returns The screen.
 */
export function SagaScreen({ id, name, view, onView, follows }: SagaProps): ReactElement {
  const { t } = useTranslation();
  const rights = useRights();
  const canAsk = rights.holds("acquisition.request");
  const followed = followedKeys(follows, rights);
  const saga = useQuery(sagaQuery(id));
  const { released, ahead } = sagaTitles(saga.data?.matches ?? [], today());
  const drawn = kept(released, view.only ?? "all", followed);
  const set = (change: Partial<ExploreView>) => onView(changed(view, change));
  const counted = (mark: string) => released.filter((title) => markOf(title, followed) === mark).length;
  return (
    <ExploreFrame screenKey="saga" head={(
      <>
        <Head name={name} line={t("screens.explore.saga")} picture={null} shape="studio" />
        {saga.data && !saga.data.possessionUnknown ? (
          <Meter tally={{ held: counted("held"), followed: counted("followed"), missing: counted("missing") }} />
        ) : null}
      </>
    )}>
      <Filters only={view.only ?? "all"} onOnly={(only) => set({ only })} />
      {saga.data?.possessionUnknown ? <Note part="explore/unknown">{t("screens.explore.possessionUnknown")}</Note> : null}
      <Ahead titles={ahead} total={ahead.length} open={view.ahead === true} onToggle={() => set({ ahead: !view.ahead })}
        followed={followed} />
      {saga.isError ? (
        <SurfaceError subject={t("screens.explore.listSubject")} failure={saga.error} onRetry={() => void saga.refetch()} />
      ) : saga.data === undefined ? <ReadingPosters />
        : drawn.length === 0 ? (
          <NothingThere lead={t(released.length === 0 ? "screens.explore.none.movie" : "screens.explore.filtered")} said="" />
        ) : (
          <>
            <SortLine>{t("screens.explore.sorted")}</SortLine>
            <TitleGallery titles={drawn} followed={followed} role={false} question={`saga:${id}:${view.only ?? "all"}`} />
          </>
        )}
    </ExploreFrame>
  );
}
