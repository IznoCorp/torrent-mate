// THE SPLIT VIEW'S THREE BOXES. Narrow, none takes one: the page is drawn as if they were not there.
import { cva } from "../cva";

/**
 * The cards of a list beside the panel, as rows (choice 2B of 2027-01-01): one column, as many under the eye as the
 * cards showed in two.
 *
 * THE TITLE IS WHOLE AND ITS STATE STANDS ON ITS LINE; the sentence saying why it is there stays, whole too. What a row
 * leaves out — the ladder, who asked, a torrent's figures — the panel says beside it for the row chosen.
 *
 * READ THROUGH THE CARD'S OWN CLASSES, never drawn into its markup: the list is the same string beside the panel or not.
 */
const PANEL_ROWS =
  // OVER EVERY LIST'S OWN FLOOR (`followRows`, the card's): a row is as tall as what it says.
  // ONE UNDER WAY HOLDS TWO LINES OF TITLE: its state's words and its act change by themselves, and take the title's width.
  "[&_.card]:min-h-0! [&_.card:has(.striprow)]:min-h-[76px]! [&_.sec]:grid-cols-1 [&_.sec]:gap-0 [&_.swipe]:rounded-none " +
  "[&_.card]:rounded-none [&_.card]:border-x-0 [&_.card]:border-t-0 [&_.card]:bg-background [&_.card:hover]:bg-muted " +
  // THE ONE CHOSEN: the menu's own ground, and a bar at its edge. An inset shadow, so that nothing moves.
  "[&_.card[data-chosen]]:bg-[color-mix(in_oklab,var(--color-primary)_14%,var(--color-background))] " +
  "[&_.card[data-chosen]]:[box-shadow:inset_3px_0_0_var(--color-primary)] " +
  // THE WHOLE ROW CHOOSES: its body answers for the margins around its words, under the row's own controls.
  "[&_.card]:isolate [&_.cbody]:after:absolute [&_.cbody]:after:inset-0 [&_.cbody]:after:content-[''] " +
  "[&_.ccol>div:not(.ctop)]:pointer-events-none [&_.ccol>div:not(.ctop)>*]:pointer-events-auto " +
  // A SMALL POSTER, at a poster's own shape; a folder in the same box.
  "[&_.card>:is(.poster,.folder)]:w-[40px] [&_.card>:is(.poster,.folder)]:h-[58px] [&_.card>.folder]:aspect-auto " +
  "[&_.card>:is(.poster,.folder)]:self-center [&_.card>:is(.poster,.folder)]:ml-5 [&_.card>:is(.poster,.folder)]:my-2 " +
  "[&_.card>:is(.poster,.folder)]:rounded-1 [&_.card>.folder>.dlabel]:sr-only " +
  // THE COLUMN LIES DOWN: the facts, then the row's own act at its end. One that only opens the panel is the row's.
  "[&_.ccol]:flex-row [&_.ccol]:items-center [&_.ccol]:py-2 [&_.ccol]:px-5 [&_.ctop]:flex-1 [&_.ctop]:mb-0! " +
  "[&_.strip]:hidden [&_.striprow]:hidden [&_[data-part='card/requester']]:hidden [&_[data-part='card/foot'][data-panel]]:hidden " +
  "[&_.ccol>div:not(.ctop)]:flex-none [&_.ccol>div:not(.ctop)]:mt-0 [&_.ccol>div:not(.ctop)]:min-h-0 " +
  "[&_[data-part='card/foot']]:w-auto [&_[data-part='card/foot']]:flex-none [&_[data-part='card/foot']]:mt-0 [&_[data-part='card/foot']]:ml-5 " +
  // THE TITLE AND ITS STATE ON ONE LINE, what completes them under. Who follows it since when is read where nothing
  // more pressing is said.
  "[&_.cbody]:grid [&_.cbody]:grid-cols-[minmax(0,1fr)_auto] [&_.cbody]:gap-x-5 [&_.cbody]:items-center " +
  "[&_.cbody>*]:col-span-full [&_.cbody>*]:mt-1 [&_.cbody>.ctitle]:col-span-1 [&_.cbody>.ctitle]:mt-0 [&_.ctitle]:text-3 " +
  "[&_.cbody>[data-part='card/meta']]:col-span-1 [&_.cbody>[data-part='card/meta']]:col-start-2 " +
  "[&_.cbody>[data-part='card/meta']]:row-start-1 [&_.cbody>[data-part='card/meta']]:mt-0 " +
  "[&_.cov]:hidden [&_.cbody:has(>.creason)_[data-part='card/caption']]:hidden " +
  // A TORRENT'S ROW: its tracker and what it owes; its figures, its date and its copies are the panel's.
  "[&_[data-part='torrents']_.cannotations]:hidden [&_[data-part='torrents/deadline']]:hidden " +
  "[&_:is([data-part='torrents/cross-seed-summary'],[data-part='torrents/obligation-origin'])]:hidden " +
  // THE SEARCH GIVES WAY TO THE PILLS, whose words are whole.
  "[&_.filters>.search]:w-auto! [&_.filters>.search]:flex-[1_1_0]! [&_.filters>.search]:min-w-[120px] " +
  "[&_.filters>.pillbar]:flex-[0_1_auto]! [&_.filters>.vswwrap.invisible]:hidden [&_.pillbar>.vswwrap.invisible]:hidden";

/** A row's own controls, over the body that answers for the whole row. */
export const rowControls = cva(
  "[&_.card>:is(button,a,[data-mediasheet])]:z-[1] [&_.ccol>div:not(.ctop)]:z-[1] [&_.ctop>:not(.cbody)]:z-[1]",
);

/** The two side by side: the list at its width, the detail at the reading column's at most. */
export const splitView = cva("", {
  variants: {
    beside: {
      true: "grid grid-cols-[minmax(0,var(--tm-split-list-w))_minmax(0,var(--tm-column-w))] "
        + "items-start gap-x-[var(--tm-split-gap)]",
      // THE PANEL TAKES ITS ROOM FROM THE PAGE WHOLE (`styles/base.css`), so the list needs no box.
      panel: `contents ${PANEL_ROWS} ${rowControls()}`,
      false: "contents",
    },
  },
});

/** The list: it stays at the left while the detail is read, scrolling by itself where it is taller than the page. */
export const splitList = cva("", {
  variants: {
    beside: {
      // The padding given back by the margin keeps a focused row's ring inside what scrolls.
      true: "flex flex-col sticky top-0 min-w-0 overflow-y-auto p-1 -m-1 "
        + "max-h-[calc(100dvh-var(--tm-head-h)-var(--tm-save-bar-h,0px))]",
      false: "contents",
    },
  },
});

/** The detail: a column as the page's own. */
export const splitDetail = cva("", {
  variants: { beside: { true: "flex flex-col gap-7 min-w-0", false: "contents" } },
});
