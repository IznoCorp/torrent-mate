// The parts every exploration page is made of: its frame, its head, its figures, its filters and what stands folded.
import type { ReactElement, ReactNode } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";

import { bridge } from "../../lib/shell-doors";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { Icon } from "../../ui/icon";
import { Tabs } from "../../ui/tabs";
import { PosterArtwork } from "../../ui/poster";
import { initials } from "../../lib/titles";
import {
  actionButton, backAction, filterPill, screen, screenBar,
} from "../../ui/variants";
import { wordAct, exploreFace, exploreName, explorePage, explorePort, foldHead, meterTrack, pickBar } from "./variants";
import type { Only, Tally } from "./shape";
import type { Kind } from "./types";

/**
 * The screen: its bar with « Retour », and its port.
 *
 * @param props.screenKey What the screen is.
 * @param props.head The head, beside the list on a wide port.
 * @param props.children The list.
 * @param props.selecting Whether a selection's bar covers the foot.
 * @returns The screen.
 */
export function ExploreFrame({ screenKey, head, children, selecting = false }: {
  screenKey: string;
  head: ReactNode;
  children: ReactNode;
  selecting?: boolean;
}): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  return (
    <section className={screen({ open: true })} data-part="screen" data-open="" data-key={screenKey}>
      <div className={screenBar({ over: "page" })} data-part="screen/bar">
        <button className={backAction({ floor: true })} data-part="screen/back" onClick={() => bridge.back()}>
          <Icon paths={icons.left} />
          {t("screens.explore.back")}
        </button>
      </div>
      <div className={explorePort({ selecting })} data-part="viewport">
        <div className={explorePage()}>
          <div className="min-w-0 flex flex-col gap-5">{head}</div>
          <div className="min-w-0 flex flex-col gap-5">{children}</div>
        </div>
      </div>
    </section>
  );
}

/**
 * The face, the name and the line under it.
 *
 * @param props.name The name.
 * @param props.line What says who or what it is.
 * @param props.picture Its picture, if there is one.
 * @param props.shape A person's or a studio's.
 * @returns The head.
 */
export function Head({ name, line, picture, shape }: {
  name: string;
  line: string;
  picture: string | null | undefined;
  shape: "person" | "studio";
}): ReactElement {
  return (
    <div className="flex items-center gap-6 @min-[900px]/port:block" data-part="explore/head">
      <span className={exploreFace({ shape })} aria-hidden="true">
        {picture ? <PosterArtwork artwork={{ source: picture, icon: "", label: initials(name) }} /> : initials(name)}
      </span>
      <div className="min-w-0 @min-[900px]/port:mt-6">
        <h1 className={exploreName()}>{name}</h1>
        {line === "" ? null : <p className="m-0 mt-2 text-3 text-muted-foreground">{line}</p>}
      </div>
    </div>
  );
}

/**
 * How much of it is held: a bar and its three figures. Drawn only where all three are known.
 *
 * @param props.tally The figures.
 * @returns The meter.
 */
export function Meter({ tally }: { tally: Tally }): ReactElement | null {
  const { t } = useTranslation();
  const total = tally.held + tally.followed + tally.missing;
  if (total <= 0) return null;
  return (
    <div data-part="explore/meter">
      <div className={meterTrack()} aria-hidden="true">
        <span style={{ width: `${(tally.held / total) * 100}%`, background: "var(--color-success)" }} />
        <span style={{ width: `${(tally.followed / total) * 100}%`, background: "var(--color-info)" }} />
      </div>
      <p className="m-0 mt-3 text-3 text-muted-foreground">
        <b className="text-success-text">{t("screens.explore.tally.held", { count: tally.held })}</b>
        {tally.followed > 0 ? <> · <b className="text-info-text">{t("screens.explore.tally.followed", { count: tally.followed })}</b></> : null}
        {" · "}{t("screens.explore.tally.missing", { count: tally.missing })}
      </p>
    </div>
  );
}

/**
 * The tabs of films and shows. Nothing where one kind is empty.
 *
 * @param props.kind The tab open.
 * @param props.movies How many films, if known.
 * @param props.shows How many shows, if known.
 * @param props.onKind Opens a tab.
 * @returns The tabs, or nothing.
 */
export function KindTabs({ kind, movies, shows, onKind }: {
  kind: Kind;
  movies: number | undefined;
  shows: number | undefined;
  onKind: (kind: Kind) => void;
}): ReactElement | null {
  const { t } = useTranslation();
  if (movies === 0 || shows === 0) return null;
  const kinds = [["movie", movies], ["show", shows]] as const;
  return (
    <div onClick={(event) => {
      const tapped = (event.target as Element).closest("[data-explore-tab]")?.getAttribute("data-explore-tab");
      if (tapped === "movie" || tapped === "show") onKind(tapped);
    }}>
      <Tabs inPlace selected={kind} attribute="data-explore-tab"
        tabs={kinds.map(([id, count]) => ({ id, label: t(`screens.explore.tab.${id}`), count }))} />
    </div>
  );
}

/**
 * « Tout », « Pas chez vous », « Chez vous ».
 *
 * @param props.only The one kept.
 * @param props.onOnly Keeps another.
 * @param props.children The other pills of the page.
 * @returns The pills.
 */
export function Filters({ only, onOnly, children }: { only: Only; onOnly: (only: Only) => void; children?: ReactNode }): ReactElement {
  const { t } = useTranslation();
  return (
    <div className="flex flex-wrap gap-3" data-part="explore/filters">
      {(["all", "missing", "held"] as const).map((one) => (
        <button key={one} type="button" className={`${filterPill()} min-h-[36px]`} aria-pressed={only === one}
          data-part={`explore/only/${one}`} onClick={() => onOnly(one)}>
          {t(`screens.explore.only.${one}`)}
        </button>
      ))}
      {children}
    </div>
  );
}

/**
 * A block folded at its head.
 *
 * @param props.label Its label.
 * @param props.count What it holds.
 * @param props.hint What it is, under the label.
 * @param props.open Whether it stands open.
 * @param props.onToggle Opens or folds it.
 * @param props.children What it holds.
 * @returns The fold.
 */
export function ExploreFold({ label, count, hint, open, onToggle, children, part }: {
  label: string;
  count: number;
  hint: string;
  open: boolean;
  onToggle: () => void;
  children: ReactNode;
  part: string;
}): ReactElement {
  const { icons } = useEngineDrawing();
  return (
    <div className="flex flex-col gap-4" data-part={part}>
      <button type="button" className={foldHead()} aria-expanded={open} onClick={onToggle}>
        <span className="flex-1 min-w-0">
          <b className="font-semibold">{label}</b>
          <span className="mt-1 block text-2 text-muted-foreground">{hint}</span>
        </span>
        <span className="text-2 font-bold text-muted-foreground">{count}</span>
        <span className={open ? "rotate-90" : undefined}><Icon paths={icons.right} /></span>
      </button>
      {open ? children : null}
    </div>
  );
}

/**
 * The line over a list: how it is ordered, and the word that starts or ends a selection.
 *
 * @param props.said What the line says.
 * @param props.selecting Whether a selection is being made.
 * @param props.onSelect Starts or ends one; none for an account that may not ask.
 * @returns The line.
 */
export function SortLine({ said, selecting, onSelect }: { said: ReactNode; selecting: boolean; onSelect?: () => void }): ReactElement {
  const { t } = useTranslation();
  return (
    <div className="flex items-center justify-between gap-5 text-2 text-muted-foreground" data-part="explore/sort">
      <span>{said}</span>
      {onSelect ? (
        <button type="button" className={wordAct()} data-part="explore/select" aria-pressed={selecting} onClick={onSelect}
          data-leaves-selection={selecting ? "" : undefined}>
          {t(selecting ? "screens.explore.selectDone" : "screens.explore.select")}
        </button>
      ) : null}
    </div>
  );
}

/**
 * The selection's bar: how many, about what they weigh, and the one button.
 *
 * @param props.count How many are taken.
 * @param props.weight About what they weigh, empty while unknown.
 * @param props.full Whether no more can be taken.
 * @param props.onFollow Asks for them.
 * @returns The bar, over the tab bar.
 */
export function PickBar({ count, weight, full, onFollow }: {
  count: number;
  weight: string;
  full: boolean;
  onFollow: () => void;
}): ReactElement {
  const { t } = useTranslation();
  const bar = (
    <div className={pickBar()} role="region" aria-label={t("screens.explore.barLabel")} data-part="explore/pick-bar">
      <span className="min-w-0 flex-1 text-3">
        <b className="block font-semibold">{t("screens.explore.picked", { count })}</b>
        <span className="text-2 text-muted-foreground">{full ? t("screens.explore.full") : weight}</span>
      </span>
      <button type="button" className={`${actionButton({ kind: "submit" })} !w-auto`} disabled={count === 0} onClick={onFollow}
        data-part="explore/follow-picked">
        {t("screens.explore.followPicked", { count })}
      </button>
    </div>
  );
  // OUTSIDE THE SCREEN, over the tab bar, where there is a document.
  return typeof document === "undefined" ? bar : createPortal(bar, document.body);
}

/**
 * A banner above the list: what it says is older than now, or could not be checked.
 *
 * @param props.children What it says.
 * @returns The note.
 */
export function Note({ children, part }: { children: ReactNode; part: string }): ReactElement {
  return <p className="m-0 rounded-3 border border-border bg-muted px-5 py-4 text-3" role="status" data-part={part}>{children}</p>;
}

