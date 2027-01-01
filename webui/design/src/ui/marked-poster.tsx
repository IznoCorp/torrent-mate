// A POSTER THAT SAYS WHERE ITS TITLE STANDS: one mark, always in the same corner, and one word under it.
//
// ONE COMPONENT FOR EVERY GALLERY THAT TELLS WHAT IS HELD FROM WHAT IS NOT. It takes facts already resolved — the mark,
// its words, the picture, the sheet's address — and knows no medium and no provider (invariant 10).
//
// A LONG PRESS, or a right click, opens the medium's panel, as in every gallery (the operator, 2027-01-01).
//
// THE POSTER IS A LINK, A REAL ONE: a middle click, a modified click and the keyboard open it as any link. Nothing is asked
// from it: a title is followed on its sheet.
import type { MouseEvent, ReactElement } from "react";

import { Icon } from "./icon";
import { PosterArtwork, type Artwork } from "./poster";
import { tile, tilePoster, tileSubtitle, tileTitle } from "./variants";
import { cornerMark, markedTile, markWord } from "./variants/mark";

/** Where a title stands, as its corner and its word say it. */
export type PosterMark = "held" | "followed" | "partial" | "missing" | "unknown";

/** The glyph each corner takes, as `Icon` draws them. */
const GLYPHS = {
  held: '<path d="M20 6 9 17l-5-5"/>',
  followed: '<path d="M6 4h12v17l-6-4.5L6 21z"/>',
} as const;

/**
 * Whether a click is the plain one, which the application answers itself; any other is the browser's (new tab).
 *
 * @param event The click.
 * @returns True for an unmodified click of the main button.
 */
export function plainClick(event: Pick<MouseEvent, "button" | "metaKey" | "ctrlKey" | "shiftKey" | "altKey">): boolean {
  return event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey;
}

/**
 * One marked poster.
 *
 * @param props.title The title, whole.
 * @param props.artwork Its picture or its fallback.
 * @param props.href The address of its sheet; none draws the poster alone.
 * @param props.onOpen Opens that sheet inside the application.
 * @param props.panel The address of the panel a long press opens, where the title has one.
 * @param props.mark Where it stands.
 * @param props.badge What the corner of a partial one reads (« 1/2 »).
 * @param props.word The word under it, empty for a title that is only absent.
 * @param props.year The year or date, already written.
 * @param props.detail A second line: the role.
 * @returns The tile.
 */
export function MarkedPoster({ title, artwork, href, onOpen, panel, mark, badge, word, year, detail }: {
  title: string;
  artwork: Artwork;
  href: string | null;
  onOpen?: () => void;
  panel?: string;
  mark: PosterMark;
  badge?: string;
  word: string;
  year: string;
  detail?: string;
}): ReactElement {
  const picture = <span className={tilePoster()}><PosterArtwork artwork={artwork} /></span>;
  const opens = (event: MouseEvent) => {
    if (!onOpen || !plainClick(event)) return;
    event.preventDefault();
    onOpen();
  };
  return (
    <div className={markedTile()} data-part="marked-poster" data-mark={mark}>
      <div className="relative" data-panel={href === null ? undefined : panel}>
        {/* THE TAP IS THE LINK'S: the fence keeps the panel around it for the long press alone. */}
        {href === null ? <span className={tile()}>{picture}</span> : (
          <a className={tile()} href={href} onClick={opens} data-verb-fence="" aria-label={title} data-part="marked-poster/sheet">{picture}</a>
        )}
        {mark === "held" || mark === "followed" || mark === "partial" ? (
          <span aria-hidden="true" className={cornerMark({ tone: mark })} data-part="marked-poster/mark">
            {mark === "partial" ? badge : <Icon paths={GLYPHS[mark]} strokeWidth={3} />}
          </span>
        ) : null}
      </div>
      <span className={tileTitle()}>{title}</span>
      <span className={tileSubtitle()}>
        {year}
        {word === "" ? null : <>{year === "" ? "" : " · "}<span className={markWord({ tone: mark })}>{word}</span></>}
      </span>
      {detail ? <span className={tileSubtitle()}>{detail}</span> : null}
    </div>
  );
}

