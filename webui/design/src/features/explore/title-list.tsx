// The gallery of a list and what stands around it: « À venir » apart, the sort line, the posters.
//
// NOTHING IS FOLLOWED FROM A LIST (the operator, 2027-01-01): a title is followed from its sheet or
// its panel, as everywhere.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";

import { dateLabel } from "../../lib/clock";
import { posterArtwork, useEngineDrawing } from "../../lib/engine-drawing";
import { providerAddress } from "../../lib/held-identity";
import { mediumAddress } from "../../lib/medium-address";
import { screens } from "../../lib/shell-doors";
import { Icon } from "../../ui/icon";
import { plainClick } from "../../ui/marked-poster";
import { PosterArtwork } from "../../ui/poster";
import { PosterWindow } from "../../ui/poster-window";
import { Skeletons } from "../../ui/state-surfaces";
import { emptyNote, posterGrid, sectionHeading } from "../../ui/variants";
import { markOf, titleKey, type FollowedKeys } from "./shape";
import { TitleTile } from "./title-tile";
import type { ExploreTitle } from "./types";
import { aheadRow, foldHead } from "./variants";

/**
 * The posters.
 *
 * @param props.titles The titles, in the order served.
 * @param props.followed This account's follows.
 * @param props.role Whether roles are written.
 * @param props.question What the list shows: its place is kept under it.
 * @returns The gallery.
 */
export function TitleGallery({ titles, followed, role, question }: {
  titles: readonly ExploreTitle[];
  followed: FollowedKeys;
  role: boolean;
  question: string;
}): ReactElement {
  return (
    <PosterWindow count={titles.length} question={question} tileKey={(index) => titleKey(titles[index])}
      tile={(index) => <TitleTile title={titles[index]} followed={followed} role={role} />} />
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
 * A list with nothing in it.
 *
 * @param props.lead What it says first.
 * @param props.said The rest.
 * @returns The note.
 */
export function NothingThere({ lead, said }: { lead: string; said: string }): ReactElement {
  return <div className={emptyNote()} data-part="empty-state"><b>{lead}</b>{said}</div>;
}

/**
 * « À venir »: the titles announced or with no date, apart, folded with the nearest one said on its line.
 *
 * @param props.titles The nearest first, the undated last.
 * @param props.total How many there are.
 * @param props.open Whether it stands open.
 * @param props.onToggle Opens or folds it.
 * @param props.followed This account's follows.
 * @returns The block, or nothing where nothing is to come.
 */
export function Ahead({ titles, total, open, onToggle, followed }: {
  titles: readonly ExploreTitle[];
  total: number;
  open: boolean;
  onToggle: () => void;
  followed: FollowedKeys;
}): ReactElement | null {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  if (total === 0 || titles.length === 0) return null;
  const when = (title: ExploreTitle) => dateLabel(title.releaseDate) ?? t("screens.explore.undated");
  return (
    <div className="flex flex-col gap-4" data-part="explore/ahead">
      <button type="button" className={foldHead()} aria-expanded={open} onClick={onToggle} data-part="explore/ahead/head">
        <span className={sectionHeading()}>{t("screens.explore.ahead", { count: total })}</span>
        <span className="flex-1 min-w-0 text-2 text-upcoming-text [overflow-wrap:anywhere]">
          {open ? "" : `${titles[0].title}, ${when(titles[0])}`}
        </span>
        <span className={open ? "rotate-90" : undefined}><Icon paths={icons.right} /></span>
      </button>
      {open ? (
        <div className="grid gap-4 @min-[820px]/port:grid-cols-2">
          {titles.map((title) => <AheadTitle key={titleKey(title)} title={title} when={when(title)} followed={followed} />)}
        </div>
      ) : null}
    </div>
  );
}

/**
 * One title to come: its poster opens the sheet, all the rest its panel.
 *
 * @param props.title The title.
 * @param props.when Its date, written.
 * @param props.followed This account's follows.
 * @returns Its row.
 */
function AheadTitle({ title, when, followed }: { title: ExploreTitle; when: string; followed: FollowedKeys }): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const mark = markOf(title, followed);
  const address = providerAddress(title.ids, title.kind);
  return (
    <div className={aheadRow()} data-part="explore/ahead/title" data-mark={mark}
      data-panel={address === null ? undefined : mediumAddress(title.title, title)}>
      <a className="block h-[60px] w-[40px] overflow-hidden rounded-1 bg-muted [&_img]:h-full [&_img]:w-full [&_img]:object-cover"
        href={address === null ? undefined : `/media/${address.provider}/${address.id}?kind=${title.kind}`}
        aria-label={title.title}
        data-verb-fence=""
        onClick={(event) => {
          if (!plainClick(event)) return;
          event.preventDefault();
          screens?.mediaSheet(title.title, { title: title.title, ids: title.ids, kind: title.kind, poster: title.poster });
        }}>
        <PosterArtwork artwork={posterArtwork(icons, title.poster, title.title, title.kind)} />
      </a>
      <button type="button" className="min-h-[44px] min-w-0 [border:0] bg-transparent p-0 text-left [overflow-wrap:anywhere]">
        <b className="block text-3 font-semibold">{title.title}</b>
        <span className="mt-1 block text-2 text-upcoming-text">{when}</span>
      </button>
      {mark === "missing" ? null : (
        <span className="text-2 font-semibold text-muted-foreground">
          {t(mark === "held" || mark === "partial" ? "screens.explore.word.held" : mark === "followed"
            ? "screens.explore.word.followed" : "screens.explore.word.unknown")}
        </span>
      )}
    </div>
  );
}
