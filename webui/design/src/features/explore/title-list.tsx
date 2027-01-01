// The gallery of a list and what stands around it: « À venir » apart, the sort line, the selection, the posters.
import type { ReactElement, ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { dateLabel } from "../../lib/clock";
import { posterArtwork, useEngineDrawing } from "../../lib/engine-drawing";
import { providerAddress } from "../../lib/held-identity";
import { screens } from "../../lib/shell-doors";
import { Icon } from "../../ui/icon";
import { plainClick } from "../../ui/marked-poster";
import { PosterArtwork } from "../../ui/poster";
import { PosterWindow } from "../../ui/poster-window";
import { Skeletons } from "../../ui/state-surfaces";
import { emptyNote, posterGrid, sectionHeading } from "../../ui/variants";
import { askable, markOf, titleKey, type FollowedKeys } from "./shape";
import { tapFollow, type FollowPorts } from "./follow-acts";
import { PickBar, SortLine } from "./parts";
import type { useSelection } from "./selection";
import { TitleTile } from "./title-tile";
import type { ExploreTitle } from "./types";
import { aheadRow, foldHead } from "./variants";

/** What a list is drawn with. */
export type Marking = {
  followed: FollowedKeys;
  /** Whether the account may ask for a title: without it no « + », no selection, nothing of what is missing. */
  canAsk: boolean;
  ports: FollowPorts;
};

/**
 * The posters.
 *
 * @param props.titles The titles, in the order served.
 * @param props.marking Where each stands.
 * @param props.selection The selection being made, if any.
 * @param props.role Whether roles are written.
 * @param props.question What the list shows: its place is kept under it.
 * @returns The gallery.
 */
export function TitleGallery({ titles, marking, selection, role, question }: {
  titles: readonly ExploreTitle[];
  marking: Marking;
  selection?: ReturnType<typeof useSelection>;
  role: boolean;
  question: string;
}): ReactElement {
  const { t } = useTranslation();
  return (
    <PosterWindow count={titles.length} question={question} tileKey={(index) => titleKey(titles[index])}
      tile={(index) => {
        const title = titles[index];
        const pick = selection?.selecting ? selection.pickOf(title) : undefined;
        return (
          <TitleTile title={title} followed={marking.followed} role={role}
            onAdd={marking.canAsk ? (one) => void tapFollow(one, marking.ports) : undefined}
            pick={pick && { ...pick, label: t("screens.explore.pick", { title: title.title }) }} />
        );
      }} />
  );
}

/**
 * The selection's word over the list and its bar under it.
 *
 * @param props.said What the sort line says.
 * @param props.marking Where each title stands.
 * @param props.selection The selection.
 * @returns The line, and the bar while a selection is being made.
 */
export function SelectionHead({ said, marking, selection }: {
  said: ReactNode;
  marking: Marking;
  selection: ReturnType<typeof useSelection>;
}): ReactElement {
  return (
    <>
      <SortLine said={said} selecting={selection.selecting} onSelect={marking.canAsk ? selection.toggle : undefined} />
      {selection.selecting ? (
        <PickBar count={selection.count} weight={selection.weight} full={selection.full} onFollow={selection.follow} />
      ) : null}
    </>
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
 * @param props.marking Where each stands.
 * @returns The block, or nothing where nothing is to come.
 */
export function Ahead({ titles, total, open, onToggle, marking }: {
  titles: readonly ExploreTitle[];
  total: number;
  open: boolean;
  onToggle: () => void;
  marking: Marking;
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
          {titles.map((title) => <AheadTitle key={titleKey(title)} title={title} when={when(title)} marking={marking} />)}
        </div>
      ) : null}
    </div>
  );
}

/**
 * One title to come.
 *
 * @param props.title The title.
 * @param props.when Its date, written.
 * @param props.marking Where it stands.
 * @returns Its row.
 */
function AheadTitle({ title, when, marking }: { title: ExploreTitle; when: string; marking: Marking }): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const mark = markOf(title, marking.followed);
  const address = providerAddress(title.ids, title.kind);
  return (
    <div className={aheadRow()} data-part="explore/ahead/title" data-mark={mark}>
      <a className="block h-[60px] w-[40px] overflow-hidden rounded-1 bg-muted [&_img]:h-full [&_img]:w-full [&_img]:object-cover"
        href={address === null ? undefined : `/media/${address.provider}/${address.id}?kind=${title.kind}`}
        aria-label={title.title}
        onClick={(event) => {
          if (!plainClick(event)) return;
          event.preventDefault();
          screens?.mediaSheet(title.title, { title: title.title, ids: title.ids, kind: title.kind, poster: title.poster });
        }}>
        <PosterArtwork artwork={posterArtwork(icons, title.poster, title.title, title.kind)} />
      </a>
      <span className="min-w-0 [overflow-wrap:anywhere]">
        <b className="block text-3 font-semibold">{title.title}</b>
        <span className="mt-1 block text-2 text-upcoming-text">{when}</span>
      </span>
      {mark === "missing" && marking.canAsk ? (
        <button type="button" className="grid h-[44px] w-[44px] place-items-center [border:0] bg-transparent p-0"
          aria-label={t("screens.explore.add", { title: title.title })} data-part="explore/ahead/add"
          onClick={() => void tapFollow(title, marking.ports)}>
          <span className="grid h-[32px] w-[32px] place-items-center rounded-full border-2 border-primary text-primary-text [&_svg]:h-[18px] [&_svg]:w-[18px]">
            <Icon paths={icons.plus} strokeWidth={2.6} />
          </span>
        </button>
      ) : askable(mark) ? null : (
        <span className="text-2 font-semibold text-muted-foreground">
          {t(mark === "held" || mark === "partial" ? "screens.explore.word.held" : mark === "followed"
            ? "screens.explore.word.followed" : "screens.explore.word.unknown")}
        </span>
      )}
    </div>
  );
}
