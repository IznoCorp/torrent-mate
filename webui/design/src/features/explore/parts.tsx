// The parts every exploration page is made of: its frame, its head, its figures and the rows that open another list.
import type { ReactElement, ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { dateLabel } from "../../lib/clock";
import { bridge } from "../../lib/shell-doors";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { Icon } from "../../ui/icon";
import { PosterArtwork } from "../../ui/poster";
import { initials } from "../../lib/titles";
import { backAction, screen, screenBar, sectionHeading } from "../../ui/variants";
import { aheadRow, exploreFace, exploreName, explorePage, explorePort, asideRow, meterTrack } from "./variants";
import type { Tally } from "./shape";
import type { ExploreTitle } from "./types";

/**
 * The screen: its bar with « Retour », and its port.
 *
 * @param props.screenKey What the screen is.
 * @param props.head The head, beside the list on a wide port.
 * @param props.children The list.
 * @returns The screen.
 */
export function ExploreFrame({ screenKey, head, children }: {
  screenKey: string;
  head: ReactNode;
  children: ReactNode;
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
      <div className={explorePort()} data-part="viewport">
        <div className={explorePage()}>
          <div className="min-w-0 flex flex-col gap-5">{head}</div>
          <div className="min-w-0 flex flex-col gap-4">{children}</div>
        </div>
      </div>
    </section>
  );
}

/**
 * The face, and beside it the name, the line under it and the figures: one block on a phone.
 *
 * @param props.name The name.
 * @param props.line What says who or what it is.
 * @param props.picture Its picture, if there is one.
 * @param props.shape A person's or a studio's.
 * @param props.children The figures.
 * @returns The head.
 */
export function Head({ name, line, picture, shape, children }: {
  name: string;
  line: string;
  picture: string | null | undefined;
  shape: "person" | "studio";
  children?: ReactNode;
}): ReactElement {
  return (
    <div className="flex items-center gap-5 @min-[900px]/port:block" data-part="explore/head">
      <span className={exploreFace({ shape, logo: shape === "studio" && Boolean(picture) })} aria-hidden="true">
        {picture ? <PosterArtwork artwork={{ source: picture, icon: "", label: initials(name) }} /> : initials(name)}
      </span>
      <div className="min-w-0 flex-1 @min-[900px]/port:mt-6">
        <h1 className={exploreName()}>{name}</h1>
        {line === "" ? null : <p className="m-0 mt-1 text-3 text-muted-foreground @min-[900px]/port:mt-2">{line}</p>}
        {children}
      </div>
    </div>
  );
}

/**
 * How much of it is held: a bar and its figures, which add up to the list. Drawn only where all are known.
 *
 * @param props.tally The figures.
 * @returns The meter.
 */
export function Meter({ tally }: { tally: Tally }): ReactElement | null {
  const { t } = useTranslation();
  const total = tally.held + tally.followed + tally.missing + tally.unknown;
  if (total <= 0) return null;
  return (
    <div className="flex flex-col-reverse gap-2 mt-1 @min-[900px]/port:mt-5 @min-[900px]/port:flex-col @min-[900px]/port:gap-3" data-part="explore/meter">
      <div className={meterTrack()} aria-hidden="true">
        <span style={{ width: `${(tally.held / total) * 100}%`, background: "var(--color-success)" }} />
        <span style={{ width: `${(tally.followed / total) * 100}%`, background: "var(--color-info)" }} />
      </div>
      <p className="m-0 text-3 text-muted-foreground">
        <b className="text-success-text">{t("screens.explore.tally.held", { count: tally.held })}</b>
        {tally.followed > 0 ? <> · <b className="text-info-text">{t("screens.explore.tally.followed", { count: tally.followed })}</b></> : null}
        {" · "}{t("screens.explore.tally.missing", { count: tally.missing })}
        {tally.unknown > 0 ? <> · {t("screens.explore.tally.unknown", { count: tally.unknown })}</> : null}
      </p>
    </div>
  );
}

/**
 * « À venir », the one line over a list that opens the titles to come, as a list of their own.
 *
 * @param props.count How many that list holds.
 * @param props.nearest The first of them, once read.
 * @param props.onOpen Opens it.
 * @returns The row, or nothing where nothing is to come.
 */
export function AheadRow({ count, nearest, onOpen }: {
  count: number;
  nearest: ExploreTitle | undefined;
  onOpen: () => void;
}): ReactElement | null {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  if (count === 0) return null;
  return (
    <button type="button" className={aheadRow()} data-part="explore/aside/upcoming" onClick={onOpen}>
      <span className={`${sectionHeading()} flex-none`}>{t("screens.explore.ahead", { count })}</span>
      <span className="flex-1 min-w-0 text-2 text-upcoming-text truncate">
        {nearest ? `${nearest.title}, ${dateLabel(nearest.releaseDate) ?? t("screens.explore.undated")}` : ""}
      </span>
      <Icon paths={icons.right} />
    </button>
  );
}

/**
 * The row at the foot of a list that opens what it sets aside, as a list of its own.
 *
 * @param props.part Its name in the page.
 * @param props.label Its label.
 * @param props.hint What it is, under the label.
 * @param props.count How many titles that list holds.
 * @param props.onOpen Opens it.
 * @returns The row.
 */
export function AsideRow({ part, label, hint, count, onOpen }: {
  part: string;
  label: string;
  hint: string;
  count: number;
  onOpen: () => void;
}): ReactElement {
  const { icons } = useEngineDrawing();
  return (
    <button type="button" className={asideRow()} data-part={part} onClick={onOpen}>
      <span className="flex-1 min-w-0">
        <b className="font-semibold">{label}</b>
        <span className="mt-1 block text-2 text-muted-foreground">{hint}</span>
      </span>
      <span className="text-2 font-bold text-muted-foreground">{count}</span>
      <Icon paths={icons.right} />
    </button>
  );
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
