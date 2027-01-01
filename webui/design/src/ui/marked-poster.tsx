// A POSTER THAT SAYS WHERE ITS TITLE STANDS: one mark, always in the same corner, and one word under it.
//
// ONE COMPONENT FOR EVERY GALLERY THAT TELLS WHAT IS HELD FROM WHAT IS NOT. It takes facts already resolved — the mark,
// its words, the picture, the sheet's address — and knows no medium and no provider (invariant 10).
//
// THE POSTER IS A LINK, A REAL ONE: a middle click, a modified click and the keyboard open it as any link. The mark that
// asks for something is a button beside it, never inside it.
import type { MouseEvent, ReactElement } from "react";

import { Icon } from "./icon";
import { PosterArtwork, type Artwork } from "./poster";
import { tile, tilePoster, tileSubtitle, tileTitle } from "./variants";
import { cornerMark, cornerPress, markedTile, markWord, pickMark } from "./variants/mark";

/** Where a title stands, as its corner and its word say it. */
export type PosterMark = "held" | "followed" | "partial" | "missing" | "unknown";

/** The glyph each corner takes, as `Icon` draws them. */
const GLYPHS = {
  held: '<path d="M20 6 9 17l-5-5"/>',
  followed: '<path d="M6 4h12v17l-6-4.5L6 21z"/>',
  add: '<path d="M12 5v14M5 12h14"/>',
} as const;

/** What the selection says of a tile: whether it is taken, and how it is taken or given back. */
export type PosterPick = { picked: boolean; full: boolean; label: string; toggle: () => void };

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
 * @param props.mark Where it stands.
 * @param props.badge What the corner of a partial one reads (« 1/2 »).
 * @param props.word The word under it, empty for a title that is only absent.
 * @param props.year The year or date, already written.
 * @param props.detail A second line: the role.
 * @param props.add The one-tap ask, where the account may ask and nothing of it is asked.
 * @param props.pick The selection's check, while one is being made.
 * @returns The tile.
 */
export function MarkedPoster({ title, artwork, href, onOpen, mark, badge, word, year, detail, add, pick }: {
  title: string;
  artwork: Artwork;
  href: string | null;
  onOpen?: () => void;
  mark: PosterMark;
  badge?: string;
  word: string;
  year: string;
  detail?: string;
  add?: { label: string; run: () => void };
  pick?: PosterPick;
}): ReactElement {
  const picture = <span className={tilePoster()}><PosterArtwork artwork={artwork} /></span>;
  const opens = (event: MouseEvent) => {
    if (!onOpen || !plainClick(event)) return;
    event.preventDefault();
    onOpen();
  };
  return (
    <div className={markedTile()} data-part="marked-poster" data-mark={mark}>
      <div className="relative">
        {pick ? (
          <button type="button" className={tile()} aria-pressed={pick.picked} aria-label={pick.label}
            disabled={pick.full && !pick.picked} onClick={pick.toggle}>{picture}</button>
        ) : href === null ? <span className={tile()}>{picture}</span> : (
          <a className={tile()} href={href} onClick={opens} aria-label={title} data-part="marked-poster/sheet">{picture}</a>
        )}
        {pick ? (
          <span aria-hidden="true" className={pickMark({ picked: pick.picked })}><Icon paths={GLYPHS.held} strokeWidth={3} /></span>
        ) : add ? (
          <button type="button" className={cornerPress()} aria-label={add.label} onClick={add.run} data-part="marked-poster/add">
            <span className={cornerMark({ tone: "add" })}><Icon paths={GLYPHS.add} strokeWidth={2.6} /></span>
          </button>
        ) : mark === "held" || mark === "followed" || mark === "partial" ? (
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

