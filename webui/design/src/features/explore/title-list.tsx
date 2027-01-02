// The titles of a list, as posters or as cards, and what stands in their place while there are none.
//
// NOTHING IS FOLLOWED FROM A LIST (the operator, 2027-01-01): a title is followed from its sheet or
// its panel, as everywhere.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";

import { useEngineDrawing } from "../../lib/engine-drawing";
import { refusalCode } from "../../lib/refusal";
import { Markup } from "../../ui/markup";
import { PosterWindow } from "../../ui/poster-window";
import { Skeletons, SurfaceError } from "../../ui/state-surfaces";
import { cardColumns, emptyNote, posterGrid } from "../../ui/variants";
import { titleKey, type FollowedKeys } from "./shape";
import { titleCardMarkup, titleTileMarkup } from "./title-tile";
import type { ExploreTitle } from "./types";
import type { ExploreView } from "./view";

/**
 * The titles, as posters or as cards.
 *
 * @param props.titles The titles, in the order drawn.
 * @param props.followed This account's follows.
 * @param props.role Whether roles are written.
 * @param props.mode The layout: posters, unless the list is asked.
 * @param props.question What the list shows: its place is kept under it.
 * @returns The list.
 */
export function TitleList({ titles, followed, role, mode, question }: {
  titles: readonly ExploreTitle[];
  followed: FollowedKeys;
  role: boolean;
  mode: ExploreView["mode"];
  question: string;
}): ReactElement {
  const { icons } = useEngineDrawing();
  const drawn = mode === "list" ? titleCardMarkup : titleTileMarkup;
  return (
    <PosterWindow count={titles.length} question={`${question}:${mode ?? "grid"}`} tileKey={(index) => titleKey(titles[index])}
      grid={mode === "list" ? cardColumns() : undefined}
      tile={(index) => <Markup html={drawn(icons, titles[index], followed, role)} />} />
  );
}

/** The places of a list being read. */
export function ReadingPosters(): ReactElement {
  const { t } = useTranslation();
  return (
    <div data-part="explore/reading" role="status">
      <p className="m-0 mb-4 text-2 text-muted-foreground">{t("screens.explore.reading")}</p>
      <div className={posterGrid()}><Skeletons count={12} shape="tile" /></div>
    </div>
  );
}

/**
 * A page that could not be read. One the catalogue does not know says so: the refusal's own words speak of a medium of
 * the library, and trying again would answer the same.
 *
 * @param props.page Which page.
 * @param props.subject What could not be read, for any other failure.
 * @param props.failure The refused read.
 * @param props.onRetry Reads again.
 * @returns The note, or the error and its retry.
 */
export function PageUnread({ page, subject, failure, onRetry }: {
  page: "person" | "studio" | "network" | "saga"; subject: string; failure: unknown; onRetry: () => void;
}): ReactElement {
  const { t } = useTranslation();
  return refusalCode(failure) === "media.not_found"
    ? <div className={emptyNote()} data-part="empty-state"><b>{t(`screens.explore.notKnown.${page}`)}</b></div>
    : <SurfaceError subject={subject} failure={failure} onRetry={onRetry} />;
}

/** What stands over « Afficher la suite » while nothing read so far is kept. */
export function NothingYet(): ReactElement {
  const { t } = useTranslation();
  return <p className={emptyNote()} data-part="explore/not-yet">{t("screens.explore.notYet")}</p>;
}

/**
 * A list with nothing in it.
 *
 * @param props.nothing Whether the catalogue itself names nothing.
 * @param props.searched Whether a search is what keeps nothing.
 * @returns The note.
 */
export function NothingThere({ nothing, searched }: { nothing: boolean; searched: boolean }): ReactElement {
  const { t } = useTranslation();
  return (
    <div className={emptyNote()} data-part="empty-state">
      <b>{t(nothing ? "screens.explore.none" : searched ? "screens.explore.notFound" : "screens.explore.filtered")}</b>
      {nothing ? t("screens.explore.noneSaid") : ""}
    </div>
  );
}
